using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace LingyinDesktopPet
{
    internal sealed class AgentBackendHost : IDisposable
    {
        private readonly object _sync = new object();
        private Process _process;
        private Thread _startupThread;
        private bool _started;
        private bool _disposed;

        public event Action<int> Ready;
        public event Action<string> Failed;

        public int Port { get; private set; }
        public bool IsReady { get; private set; }
        public string ErrorMessage { get; private set; }

        public string AssistantUrl
        {
            get { return Port > 0 ? "http://127.0.0.1:" + Port + "/assistant/" : null; }
        }

        public void Start()
        {
            lock (_sync)
            {
                if (_started || _disposed) return;
                _started = true;
                _startupThread = new Thread(StartWorker);
                _startupThread.IsBackground = true;
                _startupThread.Name = "LingyinAgentStartup";
                _startupThread.Start();
            }
        }

        private void StartWorker()
        {
            Process startedProcess = null;
            try
            {
                Port = FindFreePort();
                ProcessStartInfo startInfo = BuildStartInfo(Port);
                startedProcess = Process.Start(startInfo);
                if (startedProcess == null) throw new InvalidOperationException("无法启动办公 Agent 后端。");
                bool stopImmediately;
                lock (_sync)
                {
                    stopImmediately = _disposed;
                    if (!stopImmediately) _process = startedProcess;
                }
                if (stopImmediately)
                {
                    StopProcessTree(startedProcess);
                    return;
                }

                DateTime deadline = DateTime.UtcNow.AddSeconds(60);
                while (!_disposed && DateTime.UtcNow < deadline)
                {
                    if (startedProcess.HasExited)
                        throw new InvalidOperationException("办公 Agent 后端提前退出，退出码 " + startedProcess.ExitCode + "。");
                    if (ProbeHealth(Port))
                    {
                        IsReady = true;
                        Action<int> handler = Ready;
                        if (handler != null) handler(Port);
                        return;
                    }
                    Thread.Sleep(250);
                }
                if (!_disposed) throw new TimeoutException("办公 Agent 后端启动超时。");
            }
            catch (Exception ex)
            {
                if (_disposed) return;
                ErrorMessage = ex.Message;
                Action<string> handler = Failed;
                if (handler != null) handler(ErrorMessage);
            }
        }

        private static ProcessStartInfo BuildStartInfo(int port)
        {
            string appDirectory = AppDomain.CurrentDomain.BaseDirectory;
            string packagedBackend = Path.Combine(appDirectory, "backend", "LingyinAgentBackend.exe");
            string executable;
            string arguments;
            string workingDirectory;
            string developmentRoot = null;

            if (File.Exists(packagedBackend))
            {
                executable = packagedBackend;
                workingDirectory = Path.GetDirectoryName(packagedBackend);
                arguments = "--host 127.0.0.1 --port " + port + " --parent-pid " + Process.GetCurrentProcess().Id;
            }
            else
            {
                developmentRoot = FindDevelopmentRoot(appDirectory);
                if (developmentRoot == null)
                    throw new FileNotFoundException("没有找到随程序提供的办公 Agent 后端。");
                workingDirectory = Path.Combine(developmentRoot, "assistant", "backend");
                string venvPython = Path.Combine(workingDirectory, ".venv", "Scripts", "python.exe");
                executable = File.Exists(venvPython) ? venvPython : "python.exe";
                arguments = Quote(Path.Combine(workingDirectory, "server.py"))
                    + " --host 127.0.0.1 --port " + port
                    + " --parent-pid " + Process.GetCurrentProcess().Id;
            }

            string storage = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
                "LingyinDesktopPet",
                "agent-data");
            Directory.CreateDirectory(storage);
            string databasePath = Path.Combine(storage, "lingyin.sqlite3").Replace('\\', '/');

            ProcessStartInfo info = new ProcessStartInfo(executable, arguments);
            info.WorkingDirectory = workingDirectory;
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.WindowStyle = ProcessWindowStyle.Hidden;
            info.EnvironmentVariables["BACKEND_STORAGE_DIR"] = storage;
            info.EnvironmentVariables["DATABASE_URL"] = "sqlite:///" + databasePath;
            info.EnvironmentVariables["OPENAI_COMPAT_BASE_URL"] = "https://api.deepseek.com";
            info.EnvironmentVariables["OPENAI_COMPAT_DEFAULT_MODEL"] = "deepseek-v4-flash";
            info.EnvironmentVariables["OPENAI_COMPAT_SUPPORTS_STREAM"] = "true";

            if (string.IsNullOrWhiteSpace(info.EnvironmentVariables["OPENAI_COMPAT_API_KEY"]) && developmentRoot != null)
            {
                string keyPath = Path.Combine(developmentRoot, "testapi.txt");
                if (File.Exists(keyPath))
                {
                    string key = File.ReadAllText(keyPath).Trim();
                    if (key.StartsWith("sk-", StringComparison.Ordinal))
                        info.EnvironmentVariables["OPENAI_COMPAT_API_KEY"] = key;
                }
            }
            return info;
        }

        private static string FindDevelopmentRoot(string appDirectory)
        {
            DirectoryInfo cursor = new DirectoryInfo(appDirectory);
            for (int i = 0; i < 4 && cursor != null; i++, cursor = cursor.Parent)
            {
                string server = Path.Combine(cursor.FullName, "assistant", "backend", "server.py");
                if (File.Exists(server)) return cursor.FullName;
            }
            return null;
        }

        private static string Quote(string value)
        {
            return "\"" + value.Replace("\"", "\\\"") + "\"";
        }

        private static int FindFreePort()
        {
            TcpListener listener = new TcpListener(IPAddress.Loopback, 0);
            listener.Start();
            try { return ((IPEndPoint)listener.LocalEndpoint).Port; }
            finally { listener.Stop(); }
        }

        private static bool ProbeHealth(int port)
        {
            try
            {
                HttpWebRequest request = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + "/api/health");
                request.Proxy = null;
                request.Timeout = 750;
                request.ReadWriteTimeout = 750;
                request.KeepAlive = false;
                using (HttpWebResponse response = (HttpWebResponse)request.GetResponse())
                    return response.StatusCode == HttpStatusCode.OK;
            }
            catch { return false; }
        }

        private static bool ProbeConfiguredModelProfile(int port)
        {
            try
            {
                HttpWebRequest request = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + "/api/models");
                request.Proxy = null;
                request.Timeout = 1500;
                request.ReadWriteTimeout = 1500;
                request.KeepAlive = false;
                using (HttpWebResponse response = (HttpWebResponse)request.GetResponse())
                using (StreamReader reader = new StreamReader(response.GetResponseStream()))
                {
                    string json = reader.ReadToEnd();
                    return response.StatusCode == HttpStatusCode.OK
                        && Regex.IsMatch(
                            json,
                            "\\\"model_name\\\"\\s*:\\s*\\\"[^\\\"]+\\\"",
                            RegexOptions.IgnoreCase);
                }
            }
            catch { return false; }
        }

        public static int RunSmokeTest()
        {
            using (AgentBackendHost host = new AgentBackendHost())
            using (ManualResetEvent completed = new ManualResetEvent(false))
            {
                bool ok = false;
                host.Ready += delegate(int port)
                {
                    ok = ProbeHealth(port) && ProbeConfiguredModelProfile(port);
                    completed.Set();
                };
                host.Failed += delegate(string message) { Console.Error.WriteLine("AGENT_SMOKE_FAILED " + message); completed.Set(); };
                host.Start();
                if (!completed.WaitOne(TimeSpan.FromSeconds(70)))
                {
                    Console.Error.WriteLine("AGENT_SMOKE_FAILED timeout");
                    return 1;
                }
                if (!ok) return 1;
                Console.WriteLine("AGENT_SMOKE_OK configured-model=true port=" + host.Port);
                return 0;
            }
        }

        public void Dispose()
        {
            Thread startupThread;
            Process process;
            lock (_sync)
            {
                if (_disposed) return;
                _disposed = true;
                startupThread = _startupThread;
                process = _process;
            }
            if (startupThread != null && startupThread != Thread.CurrentThread)
            {
                try { startupThread.Join(2000); } catch { }
            }
            lock (_sync)
            {
                if (_process != null) process = _process;
                _process = null;
            }
            StopProcessTree(process);
        }

        private static void StopProcessTree(Process process)
        {
            if (process == null) return;
            try
            {
                if (!process.HasExited)
                {
                    using (Process terminator = Process.Start(new ProcessStartInfo(
                        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "taskkill.exe"),
                        "/PID " + process.Id + " /T /F")
                    {
                        UseShellExecute = false,
                        CreateNoWindow = true,
                        WindowStyle = ProcessWindowStyle.Hidden
                    }))
                    {
                        if (terminator != null) terminator.WaitForExit(5000);
                    }
                    process.WaitForExit(3000);
                    if (!process.HasExited)
                    {
                        process.Kill();
                        process.WaitForExit(3000);
                    }
                }
            }
            catch { }
            finally { process.Dispose(); }
        }
    }

    internal sealed class AssistantWindowSettings
    {
        private const double MinimumOpacity = 0.55;
        private readonly string _path;
        public int Width = 440;
        public int Height = 620;
        public bool TopMost = false;
        public double Opacity = 1.0;

        public AssistantWindowSettings()
        {
            string folder = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
                "LingyinDesktopPet");
            _path = Path.Combine(folder, "assistant-window.ini");
        }

        public void Load()
        {
            if (!File.Exists(_path)) return;
            foreach (string raw in File.ReadAllLines(_path))
            {
                int split = raw.IndexOf('=');
                if (split < 1) continue;
                string key = raw.Substring(0, split).Trim();
                string rawValue = raw.Substring(split + 1).Trim();
                int integerValue;
                bool booleanValue;
                double doubleValue;
                if (key == "Width" && int.TryParse(rawValue, out integerValue)) Width = integerValue;
                else if (key == "Height" && int.TryParse(rawValue, out integerValue)) Height = integerValue;
                else if (key == "TopMost" && bool.TryParse(rawValue, out booleanValue)) TopMost = booleanValue;
                else if (key == "Opacity" && double.TryParse(
                    rawValue,
                    NumberStyles.Float,
                    CultureInfo.InvariantCulture,
                    out doubleValue)) Opacity = doubleValue;
            }
            Width = Math.Max(360, Width);
            Height = Math.Max(480, Height);
            Opacity = ClampOpacity(Opacity);
        }

        public void Save(int width, int height)
        {
            Width = Math.Max(360, width);
            Height = Math.Max(480, height);
            Opacity = ClampOpacity(Opacity);
            string folder = Path.GetDirectoryName(_path);
            if (!Directory.Exists(folder)) Directory.CreateDirectory(folder);
            File.WriteAllLines(_path, new string[]
            {
                "Width=" + Width,
                "Height=" + Height,
                "TopMost=" + TopMost.ToString(CultureInfo.InvariantCulture),
                "Opacity=" + Opacity.ToString("0.00", CultureInfo.InvariantCulture)
            });
        }

        public static double ClampOpacity(double value)
        {
            if (double.IsNaN(value) || double.IsInfinity(value)) return 1.0;
            return Math.Max(MinimumOpacity, Math.Min(1.0, value));
        }
    }

    internal sealed class AssistantBubbleForm : Form
    {
        private const int WmNcCalcSize = 0x0083;
        private const int WmNcHitTest = 0x0084;
        private const int WmNcLeftButtonDown = 0x00A1;
        private const int HtLeft = 10;
        private const int HtRight = 11;
        private const int HtTop = 12;
        private const int HtTopLeft = 13;
        private const int HtTopRight = 14;
        private const int HtBottom = 15;
        private const int HtBottomLeft = 16;
        private const int HtBottomRight = 17;
        private const int ResizeGrip = 14;
        private const int WsThickFrame = 0x00040000;
        private readonly PetForm _pet;
        private readonly AgentBackendHost _backend;
        private readonly WebView2 _webView;
        private readonly Label _status;
        private readonly AssistantWindowSettings _windowSettings = new AssistantWindowSettings();
        private bool _webViewInitialized;
        private bool _allowClose;
        private Rectangle _restoreBounds;

        [DllImport("user32.dll")]
        private static extern bool ReleaseCapture();

        [DllImport("user32.dll")]
        private static extern IntPtr SendMessage(IntPtr window, int message, IntPtr wParam, IntPtr lParam);

        public AssistantBubbleForm(PetForm pet, AgentBackendHost backend)
        {
            _pet = pet;
            _backend = backend;
            Text = "绫音办公助手";
            FormBorderStyle = FormBorderStyle.None;
            ShowInTaskbar = false;
            StartPosition = FormStartPosition.Manual;
            MinimumSize = new Size(360, 480);
            _windowSettings.Load();
            Rectangle workingArea = Screen.PrimaryScreen.WorkingArea;
            ClientSize = new Size(
                Math.Min(_windowSettings.Width, Math.Max(360, workingArea.Width - 32)),
                Math.Min(_windowSettings.Height, Math.Max(480, workingArea.Height - 32)));
            BackColor = Color.FromArgb(242, 247, 255);
            TopMost = _windowSettings.TopMost;
            Opacity = AssistantWindowSettings.ClampOpacity(_windowSettings.Opacity);
            Padding = new Padding(0);
            ResizeRedraw = true;

            _status = new Label();
            _status.Dock = DockStyle.Fill;
            _status.TextAlign = ContentAlignment.MiddleCenter;
            _status.ForeColor = Color.FromArgb(66, 92, 130);
            _status.Font = new Font("Microsoft YaHei UI", 10.5f, FontStyle.Regular);
            _status.Text = "绫音正在准备办公助手…";
            Controls.Add(_status);

            _webView = new WebView2();
            _webView.Dock = DockStyle.Fill;
            _webView.Visible = false;
            _webView.DefaultBackgroundColor = Color.FromArgb(242, 247, 255);
            Controls.Add(_webView);
            _webView.BringToFront();

            _backend.Ready += OnBackendReady;
            _backend.Failed += OnBackendFailed;
            Shown += OnBubbleShown;
            Resize += delegate { ApplyRoundedRegion(); NotifyWindowState(); };
            ResizeEnd += delegate { SaveWindowSize(); };
            FormClosing += OnBubbleClosing;
            ApplyRoundedRegion();
        }

        protected override CreateParams CreateParams
        {
            get
            {
                const int CsDropShadow = 0x00020000;
                CreateParams parameters = base.CreateParams;
                parameters.ClassStyle |= CsDropShadow;
                // Keep native sizing behavior, while WM_NCCALCSIZE below removes the
                // visible non-client frame.  The Web UI supplies invisible edge handles.
                parameters.Style |= WsThickFrame;
                return parameters;
            }
        }

        protected override void WndProc(ref Message message)
        {
            if (message.Msg == WmNcCalcSize && message.WParam != IntPtr.Zero)
            {
                message.Result = IntPtr.Zero;
                return;
            }
            if (message.Msg == WmNcHitTest && WindowState == FormWindowState.Normal)
            {
                base.WndProc(ref message);
                long position = message.LParam.ToInt64();
                Point cursor = PointToClient(new Point(
                    unchecked((short)(position & 0xffff)),
                    unchecked((short)((position >> 16) & 0xffff))));
                bool left = cursor.X >= 0 && cursor.X < ResizeGrip;
                bool right = cursor.X <= ClientSize.Width && cursor.X > ClientSize.Width - ResizeGrip;
                bool top = cursor.Y >= 0 && cursor.Y < ResizeGrip;
                bool bottom = cursor.Y <= ClientSize.Height && cursor.Y > ClientSize.Height - ResizeGrip;
                if (left && top) message.Result = (IntPtr)HtTopLeft;
                else if (right && top) message.Result = (IntPtr)HtTopRight;
                else if (left && bottom) message.Result = (IntPtr)HtBottomLeft;
                else if (right && bottom) message.Result = (IntPtr)HtBottomRight;
                else if (left) message.Result = (IntPtr)HtLeft;
                else if (right) message.Result = (IntPtr)HtRight;
                else if (top) message.Result = (IntPtr)HtTop;
                else if (bottom) message.Result = (IntPtr)HtBottom;
                return;
            }
            base.WndProc(ref message);
        }

        private async void OnBubbleShown(object sender, EventArgs e)
        {
            if (_webViewInitialized) return;
            try
            {
                string userData = Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                    "LingyinDesktopPet",
                    "WebView2");
                Directory.CreateDirectory(userData);
                CoreWebView2Environment environment = await CoreWebView2Environment.CreateAsync(null, userData);
                await _webView.EnsureCoreWebView2Async(environment);
                _webView.CoreWebView2.Settings.AreDefaultContextMenusEnabled = false;
                _webView.CoreWebView2.Settings.AreDevToolsEnabled = false;
                _webView.CoreWebView2.Settings.IsZoomControlEnabled = false;
                _webView.CoreWebView2.WebMessageReceived += OnWebMessageReceived;
                _webView.CoreWebView2.DownloadStarting += OnDownloadStarting;
                _webView.ZoomFactor = 1.0;
                _webViewInitialized = true;
                NavigateIfReady();
            }
            catch (Exception ex)
            {
                _status.Text = "无法打开气泡界面。\r\n请确认已安装 Microsoft Edge WebView2 Runtime。\r\n\r\n" + ex.Message;
            }
        }

        private void OnBackendReady(int port)
        {
            RunOnUiThread(delegate
            {
                _status.Text = "办公助手已就绪，正在打开…";
                NavigateIfReady();
            });
        }

        private void OnBackendFailed(string message)
        {
            RunOnUiThread(delegate
            {
                _status.Text = "办公助手启动失败。\r\n\r\n" + message;
                _pet.SetAgentState("failed");
            });
        }

        private void NavigateIfReady()
        {
            if (!_webViewInitialized || !_backend.IsReady) return;
            _webView.Source = new Uri(_backend.AssistantUrl);
            _webView.Visible = true;
            _status.Visible = false;
        }

        private void OnWebMessageReceived(object sender, CoreWebView2WebMessageReceivedEventArgs e)
        {
            string json = e.WebMessageAsJson;
            string type = ExtractJsonString(json, "type");
            if (string.Equals(type, "hide-bubble", StringComparison.OrdinalIgnoreCase))
            {
                HideBubble();
                return;
            }
            if (string.Equals(type, "toggle-fullscreen", StringComparison.OrdinalIgnoreCase))
            {
                ToggleFullscreen();
                return;
            }
            if (string.Equals(type, "begin-window-resize", StringComparison.OrdinalIgnoreCase))
            {
                BeginWindowResize(ExtractJsonString(json, "direction"));
                return;
            }
            if (string.Equals(type, "set-window-topmost", StringComparison.OrdinalIgnoreCase))
            {
                bool value;
                if (TryExtractJsonBoolean(json, "value", out value)) SetAssistantTopMost(value);
                return;
            }
            if (string.Equals(type, "set-window-opacity", StringComparison.OrdinalIgnoreCase))
            {
                double value;
                if (TryExtractJsonDouble(json, "value", out value)) SetAssistantOpacity(value);
                return;
            }
            if (string.Equals(type, "exit-app", StringComparison.OrdinalIgnoreCase))
            {
                _pet.RequestExit();
                return;
            }
            if (string.Equals(type, "ui-ready", StringComparison.OrdinalIgnoreCase))
            {
                NotifyWindowState();
                return;
            }
            if (string.Equals(type, "agent-state", StringComparison.OrdinalIgnoreCase))
            {
                string state = ExtractJsonString(json, "state");
                if (!string.IsNullOrWhiteSpace(state)) _pet.SetAgentState(state);
            }
        }

        private void OnDownloadStarting(object sender, CoreWebView2DownloadStartingEventArgs e)
        {
            using (SaveFileDialog dialog = new SaveFileDialog())
            {
                dialog.Title = "保存绫音生成的文件";
                dialog.FileName = Path.GetFileName(e.ResultFilePath);
                dialog.Filter = "Office 文件|*.docx;*.xlsx;*.pptx|所有文件|*.*";
                if (dialog.ShowDialog(this) == DialogResult.OK)
                    e.ResultFilePath = dialog.FileName;
                else
                    e.Cancel = true;
                e.Handled = true;
            }
        }

        private static string ExtractJsonString(string json, string property)
        {
            if (string.IsNullOrEmpty(json)) return null;
            Match match = Regex.Match(
                json,
                "\\\"" + Regex.Escape(property) + "\\\"\\s*:\\s*\\\"(?<value>(?:\\\\.|[^\\\"])*)\\\"",
                RegexOptions.IgnoreCase);
            if (!match.Success) return null;
            return Regex.Unescape(match.Groups["value"].Value);
        }

        private void BeginWindowResize(string direction)
        {
            if (WindowState != FormWindowState.Normal) return;
            int hitTest;
            switch ((direction ?? string.Empty).ToLowerInvariant())
            {
                case "left": hitTest = HtLeft; break;
                case "right": hitTest = HtRight; break;
                case "top": hitTest = HtTop; break;
                case "bottom": hitTest = HtBottom; break;
                case "top-left": hitTest = HtTopLeft; break;
                case "top-right": hitTest = HtTopRight; break;
                case "bottom-left": hitTest = HtBottomLeft; break;
                case "bottom-right": hitTest = HtBottomRight; break;
                default: return;
            }
            ReleaseCapture();
            SendMessage(Handle, WmNcLeftButtonDown, (IntPtr)hitTest, IntPtr.Zero);
        }

        private static bool TryExtractJsonBoolean(string json, string property, out bool value)
        {
            value = false;
            if (string.IsNullOrEmpty(json)) return false;
            Match match = Regex.Match(
                json,
                "\\\"" + Regex.Escape(property) + "\\\"\\s*:\\s*(?<value>true|false)",
                RegexOptions.IgnoreCase);
            return match.Success && bool.TryParse(match.Groups["value"].Value, out value);
        }

        private static bool TryExtractJsonDouble(string json, string property, out double value)
        {
            value = 0;
            if (string.IsNullOrEmpty(json)) return false;
            Match match = Regex.Match(
                json,
                "\\\"" + Regex.Escape(property) + "\\\"\\s*:\\s*(?<value>-?(?:\\d+(?:\\.\\d*)?|\\.\\d+)(?:[eE][+-]?\\d+)?)",
                RegexOptions.IgnoreCase);
            return match.Success && double.TryParse(
                match.Groups["value"].Value,
                NumberStyles.Float,
                CultureInfo.InvariantCulture,
                out value);
        }

        private void RunOnUiThread(Action action)
        {
            if (IsDisposed) return;
            if (!IsHandleCreated) return;
            if (InvokeRequired) BeginInvoke(action);
            else action();
        }

        public void ToggleVisible()
        {
            if (Visible)
            {
                HideBubble();
                return;
            }
            RepositionNearPet();
            Show();
            _pet.SetAssistantVisible(true);
            Activate();
            NotifyWindowState();
        }

        public void RepositionNearPet()
        {
            if (IsDisposed || WindowState == FormWindowState.Maximized) return;
            Rectangle petBounds = _pet.Bounds;
            Rectangle work = Screen.FromRectangle(petBounds).WorkingArea;
            int gap = 10;
            int x = petBounds.Left - Width - gap;
            if (x < work.Left + 8) x = petBounds.Right + gap;
            x = Math.Max(work.Left + 8, Math.Min(x, work.Right - Width - 8));
            int y = petBounds.Bottom - Height;
            y = Math.Max(work.Top + 8, Math.Min(y, work.Bottom - Height - 8));
            Location = new Point(x, y);
        }

        public void SetAssistantTopMost(bool value)
        {
            _windowSettings.TopMost = value;
            TopMost = value;
            SaveWindowSize();
            NotifyWindowState();
        }

        private void SetAssistantOpacity(double value)
        {
            value = AssistantWindowSettings.ClampOpacity(value);
            _windowSettings.Opacity = value;
            Opacity = value;
            SaveWindowSize();
            NotifyWindowState();
        }

        public void Shutdown()
        {
            if (IsDisposed) return;
            _allowClose = true;
            _pet.SetAssistantVisible(false);
            SaveWindowSize();
            Hide();
            Close();
        }

        private void OnBubbleClosing(object sender, FormClosingEventArgs e)
        {
            if (_allowClose) return;
            // The in-page X button sends hide-bubble and never closes the form.  Any real
            // window close request (Alt+F4, WM_CLOSE, session shutdown) takes the complete
            // application-exit path so it cannot strand the desktop assistant or its backend.
            e.Cancel = true;
            BeginInvoke(new Action(_pet.RequestExit));
        }

        private void ApplyRoundedRegion()
        {
            if (WindowState == FormWindowState.Maximized)
            {
                Region oldFullscreenRegion = Region;
                Region = null;
                if (oldFullscreenRegion != null) oldFullscreenRegion.Dispose();
                Padding = new Padding(0);
                return;
            }
            Padding = new Padding(0);
            if (Width <= 0 || Height <= 0) return;
            const int radius = 48;
            using (GraphicsPath path = new GraphicsPath())
            {
                path.AddArc(0, 0, radius, radius, 180, 90);
                path.AddArc(Width - radius - 1, 0, radius, radius, 270, 90);
                path.AddArc(Width - radius - 1, Height - radius - 1, radius, radius, 0, 90);
                path.AddArc(0, Height - radius - 1, radius, radius, 90, 90);
                path.CloseFigure();
                Region old = Region;
                Region = new Region(path);
                if (old != null) old.Dispose();
            }
        }

        private void HideBubble()
        {
            SaveWindowSize();
            Hide();
            _pet.SetAssistantVisible(false);
        }

        private void ToggleFullscreen()
        {
            if (WindowState == FormWindowState.Maximized)
            {
                WindowState = FormWindowState.Normal;
                if (!_restoreBounds.IsEmpty) Bounds = _restoreBounds;
            }
            else
            {
                SaveWindowSize();
                _restoreBounds = Bounds;
                WindowState = FormWindowState.Maximized;
            }
            ApplyRoundedRegion();
            NotifyWindowState();
        }

        private void SaveWindowSize()
        {
            int width = WindowState == FormWindowState.Normal ? Width : _windowSettings.Width;
            int height = WindowState == FormWindowState.Normal ? Height : _windowSettings.Height;
            try { _windowSettings.Save(width, height); } catch { }
        }

        private void NotifyWindowState()
        {
            if (!_webViewInitialized || _webView.CoreWebView2 == null) return;
            try
            {
                string fullscreen = WindowState == FormWindowState.Maximized ? "true" : "false";
                string topMost = TopMost ? "true" : "false";
                string opacity = AssistantWindowSettings.ClampOpacity(Opacity).ToString(
                    "0.00",
                    CultureInfo.InvariantCulture);
                _webView.CoreWebView2.PostWebMessageAsJson(
                    "{\"type\":\"window-state\",\"fullscreen\":" + fullscreen
                    + ",\"topmost\":" + topMost
                    + ",\"opacity\":" + opacity + "}");
            }
            catch { }
        }
    }
}
