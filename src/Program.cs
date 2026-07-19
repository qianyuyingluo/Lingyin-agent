using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("绫音办公助手")]
[assembly: AssemblyProduct("绫音办公助手")]
[assembly: AssemblyDescription("绫音办公助手")]

namespace LingyinDesktopPet
{
    internal static class Program
    {
        [DllImport("user32.dll")]
        private static extern bool SetProcessDPIAware();

        [STAThread]
        private static void Main(string[] args)
        {
            if (args.Length > 0 && string.Equals(args[0], "--self-test", StringComparison.OrdinalIgnoreCase))
            {
                Environment.ExitCode = RunSelfTest();
                return;
            }
            if (args.Length > 0 && string.Equals(args[0], "--agent-smoke", StringComparison.OrdinalIgnoreCase))
            {
                Environment.ExitCode = AgentBackendHost.RunSmokeTest();
                return;
            }

            bool createdNew;
            using (Mutex mutex = new Mutex(true, "LingyinDesktopPet.SingleInstance", out createdNew))
            {
                if (!createdNew)
                {
                    MessageBox.Show("绫音已经在桌面上啦。", "绫音办公助手", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    return;
                }

                try { SetProcessDPIAware(); } catch { }
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                bool openAssistant = Array.Exists(args, delegate(string value)
                {
                    return string.Equals(value, "--open-assistant", StringComparison.OrdinalIgnoreCase);
                });
                Application.Run(new PetForm(openAssistant));
            }
        }

        private static int RunSelfTest()
        {
            try
            {
                using (Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("LingyinAtlas"))
                {
                    if (stream == null) throw new InvalidOperationException("缺少内嵌图集。 ");
                    using (Image atlas = Image.FromStream(stream))
                    {
                        if (atlas.Width % 3072 != 0 || atlas.Height % 1872 != 0 || atlas.Width / 3072 != atlas.Height / 1872)
                            throw new InvalidOperationException("图集不是 3072x1872 的整数倍：" + atlas.Width + "x" + atlas.Height);
                        VerifyAtlasFramesRender(atlas);
                    }
                }
                Console.WriteLine("SELF_TEST_OK states=9 grid=16x9 rendered=73");
                return 0;
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine("SELF_TEST_FAILED " + ex.Message);
                return 1;
            }
        }

        private static void VerifyAtlasFramesRender(Image atlas)
        {
            int[] frameCounts = new int[] { 6, 16, 16, 4, 5, 8, 6, 6, 6 };
            int sourceCellWidth = atlas.Width / 16;
            int sourceCellHeight = atlas.Height / 9;
            for (int row = 0; row < frameCounts.Length; row++)
            {
                for (int column = 0; column < frameCounts[row]; column++)
                {
                    using (Bitmap frame = new Bitmap(192, 208, PixelFormat.Format32bppPArgb))
                    using (Graphics graphics = Graphics.FromImage(frame))
                    {
                        graphics.CompositingMode = CompositingMode.SourceCopy;
                        graphics.InterpolationMode = InterpolationMode.HighQualityBicubic;
                        Rectangle source = new Rectangle(
                            column * sourceCellWidth,
                            row * sourceCellHeight,
                            sourceCellWidth,
                            sourceCellHeight);
                        graphics.DrawImage(atlas, new Rectangle(0, 0, 192, 208), source, GraphicsUnit.Pixel);
                        bool hasVisiblePixel = false;
                        for (int y = 0; y < frame.Height && !hasVisiblePixel; y += 4)
                            for (int x = 0; x < frame.Width; x += 4)
                                if (frame.GetPixel(x, y).A != 0) { hasVisiblePixel = true; break; }
                        if (!hasVisiblePixel)
                            throw new InvalidOperationException(
                                "动画帧无法渲染：row=" + row + " column=" + column);
                    }
                }
            }
        }
    }

    internal sealed class AnimationState
    {
        public readonly string Name;
        public readonly int Row;
        public readonly int FrameCount;
        public readonly int[] Durations;

        public AnimationState(string name, int row, int frameCount, int[] durations)
        {
            Name = name;
            Row = row;
            FrameCount = frameCount;
            Durations = durations;
        }
    }

    internal sealed class PetSettings
    {
        private readonly string _path;
        public int X = int.MinValue;
        public int Y = int.MinValue;
        public float Scale = 1.0f;
        public bool AlwaysOnTop = true;
        public bool AutoPlay = true;
        public bool ClickThrough = false;

        public PetSettings()
        {
            string folder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "LingyinDesktopPet");
            _path = Path.Combine(folder, "settings.ini");
        }

        public void Load()
        {
            if (!File.Exists(_path)) return;
            foreach (string raw in File.ReadAllLines(_path))
            {
                int split = raw.IndexOf('=');
                if (split < 1) continue;
                string key = raw.Substring(0, split).Trim();
                string value = raw.Substring(split + 1).Trim();
                int intValue;
                float floatValue;
                bool boolValue;
                if (key == "X" && int.TryParse(value, out intValue)) X = intValue;
                else if (key == "Y" && int.TryParse(value, out intValue)) Y = intValue;
                else if (key == "Scale" && float.TryParse(value, NumberStyles.Float, CultureInfo.InvariantCulture, out floatValue)) Scale = floatValue;
                else if (key == "AlwaysOnTop" && bool.TryParse(value, out boolValue)) AlwaysOnTop = boolValue;
                else if (key == "AutoPlay" && bool.TryParse(value, out boolValue)) AutoPlay = boolValue;
                else if (key == "ClickThrough" && bool.TryParse(value, out boolValue)) ClickThrough = boolValue;
            }
            if (Scale < 0.5f || Scale > 3.0f) Scale = 1.0f;
        }

        public void Save(int x, int y)
        {
            string folder = Path.GetDirectoryName(_path);
            if (!Directory.Exists(folder)) Directory.CreateDirectory(folder);
            string[] lines = new string[]
            {
                "X=" + x,
                "Y=" + y,
                "Scale=" + Scale.ToString(CultureInfo.InvariantCulture),
                "AlwaysOnTop=" + AlwaysOnTop,
                "AutoPlay=" + AutoPlay,
                "ClickThrough=" + ClickThrough
            };
            File.WriteAllLines(_path, lines);
        }
    }

    internal sealed class PetForm : Form
    {
        private const int DisplayCellWidth = 192;
        private const int DisplayCellHeight = 208;
        private const int GwlExStyle = -20;
        private const int WsExLayered = 0x00080000;
        private const int WsExToolWindow = 0x00000080;
        private const int WsExTransparent = 0x00000020;
        private const int UlwAlpha = 0x00000002;
        private const byte AcSrcOver = 0x00;
        private const byte AcSrcAlpha = 0x01;

        private readonly Dictionary<string, AnimationState> _states = new Dictionary<string, AnimationState>();
        private readonly Dictionary<string, IntPtr[]> _frameHandles = new Dictionary<string, IntPtr[]>();
        private readonly System.Windows.Forms.Timer _timer = new System.Windows.Forms.Timer();
        private readonly Random _random = new Random();
        private readonly PetSettings _settings = new PetSettings();
        private readonly ContextMenuStrip _menu = new ContextMenuStrip();
        private readonly NotifyIcon _tray = new NotifyIcon();
        private readonly AgentBackendHost _agentBackend;
        private readonly AssistantBubbleForm _assistantBubble;
        private Bitmap _atlas;
        private int _sourceCellWidth;
        private int _sourceCellHeight;
        private AnimationState _current;
        private int _frameIndex;
        private int _loopsRemaining;
        private bool _oneShot;
        private bool _walking;
        private double _walkingDistanceRemainder;
        private bool _dragging;
        private bool _dragMoved;
        private Point _dragCursorStart;
        private Point _dragWindowStart;
        private DateTime _nextAutoAction;
        private ToolStripMenuItem _autoItem;
        private ToolStripMenuItem _topItem;
        private ToolStripMenuItem _clickThroughItem;
        private ToolStripMenuItem _startupItem;
        private ToolStripMenuItem _sizeMenu;
        private bool _agentBusy;
        private bool _assistantVisible;
        private bool _isExiting;
        private readonly bool _openAssistantOnStart;

        [StructLayout(LayoutKind.Sequential)]
        private struct PointNative { public int X; public int Y; public PointNative(int x, int y) { X = x; Y = y; } }
        [StructLayout(LayoutKind.Sequential)]
        private struct SizeNative { public int Width; public int Height; public SizeNative(int width, int height) { Width = width; Height = height; } }
        [StructLayout(LayoutKind.Sequential, Pack = 1)]
        private struct BlendFunction { public byte BlendOp; public byte BlendFlags; public byte SourceConstantAlpha; public byte AlphaFormat; }

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool UpdateLayeredWindow(IntPtr hwnd, IntPtr hdcDst, ref PointNative pptDst, ref SizeNative psize, IntPtr hdcSrc, ref PointNative pptSrc, int crKey, ref BlendFunction pblend, int dwFlags);
        [DllImport("user32.dll")]
        private static extern IntPtr GetDC(IntPtr hwnd);
        [DllImport("user32.dll")]
        private static extern int ReleaseDC(IntPtr hwnd, IntPtr hdc);
        [DllImport("gdi32.dll")]
        private static extern IntPtr CreateCompatibleDC(IntPtr hdc);
        [DllImport("gdi32.dll")]
        private static extern IntPtr SelectObject(IntPtr hdc, IntPtr hgdiobj);
        [DllImport("gdi32.dll")]
        private static extern bool DeleteDC(IntPtr hdc);
        [DllImport("gdi32.dll")]
        private static extern bool DeleteObject(IntPtr hObject);
        [DllImport("user32.dll", EntryPoint = "GetWindowLong")]
        private static extern int GetWindowLong(IntPtr hwnd, int index);
        [DllImport("user32.dll", EntryPoint = "SetWindowLong")]
        private static extern int SetWindowLong(IntPtr hwnd, int index, int newStyle);

        public PetForm(bool openAssistantOnStart)
        {
            _openAssistantOnStart = openAssistantOnStart;
            Text = "绫音办公助手";
            FormBorderStyle = FormBorderStyle.None;
            ShowInTaskbar = false;
            StartPosition = FormStartPosition.Manual;
            DoubleBuffered = true;
            _settings.Load();
            TopMost = _settings.AlwaysOnTop;

            LoadAtlas();
            DefineStates();
            BuildFrames();
            BuildMenus();
            LoadTrayIcon();
            PlaceInitialWindow();
            _agentBackend = new AgentBackendHost();
            _assistantBubble = new AssistantBubbleForm(this, _agentBackend);

            _timer.Tick += OnAnimationTick;
            MouseDown += OnPetMouseDown;
            MouseMove += OnPetMouseMove;
            MouseUp += OnPetMouseUp;
            MouseDoubleClick += delegate(object sender, MouseEventArgs e) { if (e.Button == MouseButtons.Left) PlayOneShot("jumping", 1); };
            LocationChanged += delegate { if (_assistantBubble != null && _assistantBubble.Visible) _assistantBubble.RepositionNearPet(); };
            FormClosing += OnPetClosing;
            FormClosed += OnPetClosed;
            Shown += delegate
            {
                ApplyClickThrough();
                PlayState("idle", false, 0);
                _agentBackend.Start();
                if (_openAssistantOnStart) ToggleAssistant();
            };
            ScheduleNextAutoAction();
        }

        protected override bool ShowWithoutActivation { get { return true; } }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams cp = base.CreateParams;
                cp.ExStyle |= WsExLayered | WsExToolWindow;
                return cp;
            }
        }

        private void LoadAtlas()
        {
            using (Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("LingyinAtlas"))
            {
                if (stream == null) throw new InvalidOperationException("无法读取绫音图集。 ");
                using (Image image = Image.FromStream(stream)) _atlas = new Bitmap(image);
            }
            if (_atlas.Width % 3072 != 0 || _atlas.Height % 1872 != 0 || _atlas.Width / 3072 != _atlas.Height / 1872)
                throw new InvalidOperationException("绫音图集必须是 3072x1872 的整数倍。 ");
            _sourceCellWidth = _atlas.Width / 16;
            _sourceCellHeight = _atlas.Height / 9;
        }

        private void DefineStates()
        {
            AddState("idle", 0, 6, new int[] { 280, 110, 110, 140, 140, 320 });
            AddState("running-right", 1, 16, new int[] { 60, 60, 60, 60, 60, 60, 60, 60, 60, 60, 60, 60, 60, 60, 110, 110 });
            AddState("running-left", 2, 16, new int[] { 60, 60, 60, 60, 60, 60, 60, 60, 60, 60, 60, 60, 60, 60, 110, 110 });
            AddState("waving", 3, 4, new int[] { 140, 140, 140, 280 });
            AddState("jumping", 4, 5, new int[] { 140, 140, 140, 140, 280 });
            AddState("failed", 5, 8, new int[] { 140, 140, 140, 140, 140, 140, 140, 240 });
            AddState("waiting", 6, 6, new int[] { 150, 150, 150, 150, 150, 260 });
            AddState("running", 7, 6, new int[] { 120, 120, 120, 120, 120, 220 });
            AddState("review", 8, 6, new int[] { 150, 150, 150, 150, 150, 280 });
        }

        private void AddState(string name, int row, int frameCount, int[] durations)
        {
            _states.Add(name, new AnimationState(name, row, frameCount, durations));
        }

        private void BuildFrames()
        {
            if (_atlas == null) LoadAtlas();
            ClearFrames();
            int width = Math.Max(1, (int)Math.Round(DisplayCellWidth * _settings.Scale));
            int height = Math.Max(1, (int)Math.Round(DisplayCellHeight * _settings.Scale));

            foreach (AnimationState state in _states.Values)
            {
                IntPtr[] handles = new IntPtr[state.FrameCount];
                for (int column = 0; column < state.FrameCount; column++)
                {
                    using (Bitmap frame = new Bitmap(width, height, PixelFormat.Format32bppPArgb))
                    using (Graphics graphics = Graphics.FromImage(frame))
                    {
                        graphics.CompositingMode = CompositingMode.SourceCopy;
                        graphics.CompositingQuality = CompositingQuality.HighQuality;
                        graphics.InterpolationMode = InterpolationMode.HighQualityBicubic;
                        graphics.PixelOffsetMode = PixelOffsetMode.HighQuality;
                        Rectangle source = new Rectangle(column * _sourceCellWidth, state.Row * _sourceCellHeight, _sourceCellWidth, _sourceCellHeight);
                        graphics.DrawImage(_atlas, new Rectangle(0, 0, width, height), source, GraphicsUnit.Pixel);
                        handles[column] = frame.GetHbitmap(Color.FromArgb(0));
                    }
                }
                _frameHandles.Add(state.Name, handles);
            }
            ClientSize = new Size(width, height);
            _atlas.Dispose();
            _atlas = null;
        }

        private void ClearFrames()
        {
            foreach (IntPtr[] handles in _frameHandles.Values)
                foreach (IntPtr handle in handles)
                    if (handle != IntPtr.Zero) DeleteObject(handle);
            _frameHandles.Clear();
        }

        private void BuildMenus()
        {
            _menu.Items.Add(MakeAction("打开绫音办公助手", ToggleAssistant));
            _menu.Items.Add(new ToolStripSeparator());
            _menu.Items.Add(MakeAction("打招呼", delegate { PlayOneShot("waving", 1); }));
            _menu.Items.Add(MakeAction("跳一下", delegate { PlayOneShot("jumping", 1); }));
            _menu.Items.Add(MakeAction("散步", StartWalking));
            _menu.Items.Add(MakeAction("认真工作", delegate { PlayOneShot("running", 2); }));
            _menu.Items.Add(MakeAction("等你回应", delegate { PlayOneShot("waiting", 2); }));
            _menu.Items.Add(MakeAction("委屈一下", delegate { PlayOneShot("failed", 1); }));
            _menu.Items.Add(new ToolStripSeparator());

            _autoItem = new ToolStripMenuItem("自由活动");
            _autoItem.Checked = _settings.AutoPlay;
            _autoItem.Click += delegate { _settings.AutoPlay = !_settings.AutoPlay; _autoItem.Checked = _settings.AutoPlay; ScheduleNextAutoAction(); SaveSettings(); };
            _menu.Items.Add(_autoItem);

            _topItem = new ToolStripMenuItem("始终置顶");
            _topItem.Checked = _settings.AlwaysOnTop;
            _topItem.Click += delegate
            {
                _settings.AlwaysOnTop = !_settings.AlwaysOnTop;
                _topItem.Checked = _settings.AlwaysOnTop;
                TopMost = _settings.AlwaysOnTop;
                SaveSettings();
            };
            _menu.Items.Add(_topItem);

            _clickThroughItem = new ToolStripMenuItem("鼠标穿透（从托盘恢复）");
            _clickThroughItem.Checked = _settings.ClickThrough;
            _clickThroughItem.Click += delegate { _settings.ClickThrough = !_settings.ClickThrough; _clickThroughItem.Checked = _settings.ClickThrough; ApplyClickThrough(); SaveSettings(); };
            _menu.Items.Add(_clickThroughItem);

            _sizeMenu = new ToolStripMenuItem("大小");
            AddScaleItem("75%", 0.75f);
            AddScaleItem("100%", 1.00f);
            AddScaleItem("125%", 1.25f);
            AddScaleItem("150%", 1.50f);
            AddScaleItem("200%", 2.00f);
            AddScaleItem("250%", 2.50f);
            AddScaleItem("300%", 3.00f);
            UpdateScaleChecks();
            _menu.Items.Add(_sizeMenu);

            _startupItem = new ToolStripMenuItem("随 Windows 启动");
            _startupItem.Checked = IsStartupEnabled();
            _startupItem.Click += delegate { SetStartupEnabled(!_startupItem.Checked); _startupItem.Checked = IsStartupEnabled(); };
            _menu.Items.Add(_startupItem);
            _menu.Items.Add(MakeAction("回到右下角", MoveToBottomRight));
            _menu.Items.Add(new ToolStripSeparator());
            _menu.Items.Add(MakeAction("退出绫音办公助手（同时关闭办公后台）", RequestExit));
        }

        private ToolStripMenuItem MakeAction(string text, Action action)
        {
            ToolStripMenuItem item = new ToolStripMenuItem(text);
            item.Click += delegate { action(); };
            return item;
        }

        private void AddScaleItem(string text, float scale)
        {
            ToolStripMenuItem item = new ToolStripMenuItem(text);
            item.Tag = scale;
            item.Click += delegate { SetScale(scale); };
            _sizeMenu.DropDownItems.Add(item);
        }

        private void UpdateScaleChecks()
        {
            foreach (ToolStripItem raw in _sizeMenu.DropDownItems)
            {
                ToolStripMenuItem item = raw as ToolStripMenuItem;
                if (item != null) item.Checked = Math.Abs((float)item.Tag - _settings.Scale) < 0.01f;
            }
        }

        private void LoadTrayIcon()
        {
            using (Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("LingyinIcon"))
            {
                if (stream == null) _tray.Icon = SystemIcons.Application;
                else
                {
                    using (Icon sourceIcon = new Icon(stream)) _tray.Icon = (Icon)sourceIcon.Clone();
                }
            }
            _tray.Text = "绫音办公助手";
            _tray.Visible = true;
            _tray.ContextMenuStrip = _menu;
            _tray.DoubleClick += delegate
            {
                _settings.ClickThrough = false;
                _clickThroughItem.Checked = false;
                ApplyClickThrough();
                MoveToBottomRight();
                ToggleAssistant();
                PlayOneShot("waving", 1);
                SaveSettings();
            };
        }

        private void PlaceInitialWindow()
        {
            int width = Math.Max(1, (int)Math.Round(DisplayCellWidth * _settings.Scale));
            int height = Math.Max(1, (int)Math.Round(DisplayCellHeight * _settings.Scale));
            Rectangle work = Screen.PrimaryScreen.WorkingArea;
            int x = _settings.X == int.MinValue ? work.Right - width - 24 : _settings.X;
            int y = _settings.Y == int.MinValue ? work.Bottom - height - 24 : _settings.Y;
            Location = ClampToScreens(new Point(x, y), width, height);
            ClientSize = new Size(width, height);
        }

        private Point ClampToScreens(Point point, int width, int height)
        {
            Rectangle work = Screen.FromPoint(point).WorkingArea;
            int x = Math.Max(work.Left - width + 32, Math.Min(point.X, work.Right - 32));
            int y = Math.Max(work.Top, Math.Min(point.Y, work.Bottom - 32));
            return new Point(x, y);
        }

        private void MoveToBottomRight()
        {
            Rectangle work = Screen.PrimaryScreen.WorkingArea;
            Location = new Point(work.Right - Width - 24, work.Bottom - Height - 24);
            RenderCurrentFrame();
            SaveSettings();
        }

        private void PlayOneShot(string name, int loops)
        {
            PlayState(name, true, Math.Max(1, loops));
        }

        private void PlayState(string name, bool oneShot, int loops)
        {
            _walking = name == "running-left" || name == "running-right";
            if (_walking) _walkingDistanceRemainder = 0;
            _current = _states[name];
            _frameIndex = 0;
            _oneShot = oneShot;
            _loopsRemaining = loops;
            RenderCurrentFrame();
            _timer.Interval = _current.Durations[0];
            _timer.Start();
        }

        private void StartWalking()
        {
            if (_agentBusy || _assistantVisible) return;
            Rectangle work = Screen.FromControl(this).WorkingArea;
            bool goRight = Left + Width / 2 < work.Left + work.Width / 2;
            PlayState(goRight ? "running-right" : "running-left", true, _random.Next(3, 7));
        }

        private void OnAnimationTick(object sender, EventArgs e)
        {
            if (_current == null) return;
            if (_walking) MoveWalkingStep();

            _frameIndex++;
            if (_frameIndex >= _current.FrameCount)
            {
                _frameIndex = 0;
                if (_oneShot)
                {
                    _loopsRemaining--;
                    if (_loopsRemaining <= 0)
                    {
                        _walking = false;
                        PlayState("idle", false, 0);
                        ScheduleNextAutoAction();
                        return;
                    }
                }
                else if (_current.Name == "idle" && CanAutoAct() && DateTime.Now >= _nextAutoAction)
                {
                    BeginRandomAction();
                    return;
                }
            }
            RenderCurrentFrame();
            _timer.Interval = _current.Durations[_frameIndex];
        }

        private void MoveWalkingStep()
        {
            _walkingDistanceRemainder += 2.5 * _settings.Scale;
            int delta = Math.Max(1, (int)Math.Floor(_walkingDistanceRemainder));
            _walkingDistanceRemainder -= delta;
            bool right = _current.Name == "running-right";
            Rectangle work = Screen.FromControl(this).WorkingArea;
            int x = Left + (right ? delta : -delta);
            if (x + Width >= work.Right)
            {
                x = work.Right - Width;
                _current = _states["running-left"];
            }
            else if (x <= work.Left)
            {
                x = work.Left;
                _current = _states["running-right"];
            }
            Location = new Point(x, Top);
        }

        private void BeginRandomAction()
        {
            if (!CanAutoAct())
            {
                ScheduleNextAutoAction();
                return;
            }
            int choice = _random.Next(5);
            if (choice == 0) PlayOneShot("waving", 1);
            else if (choice == 1) PlayOneShot("jumping", 1);
            else if (choice == 2) PlayOneShot("waiting", 2);
            else if (choice == 3) PlayOneShot("running", 2);
            else PlayOneShot("review", 2);
        }

        private void ScheduleNextAutoAction()
        {
            // 自动活动只使用原地动作，并且降低到约三至六分钟一次，避免打扰办公。
            _nextAutoAction = DateTime.Now.AddSeconds(_random.Next(180, 361));
        }

        private bool CanAutoAct()
        {
            return !_agentBusy && !_assistantVisible && !_dragging && _settings.AutoPlay && !_isExiting;
        }

        private void RenderCurrentFrame()
        {
            if (_current == null || !IsHandleCreated) return;
            IntPtr bitmapHandle = _frameHandles[_current.Name][_frameIndex];
            IntPtr screenDc = GetDC(IntPtr.Zero);
            IntPtr memoryDc = CreateCompatibleDC(screenDc);
            IntPtr oldBitmap = SelectObject(memoryDc, bitmapHandle);
            try
            {
                PointNative source = new PointNative(0, 0);
                PointNative destination = new PointNative(Left, Top);
                SizeNative size = new SizeNative(Width, Height);
                BlendFunction blend = new BlendFunction { BlendOp = AcSrcOver, BlendFlags = 0, SourceConstantAlpha = 255, AlphaFormat = AcSrcAlpha };
                UpdateLayeredWindow(Handle, screenDc, ref destination, ref size, memoryDc, ref source, 0, ref blend, UlwAlpha);
            }
            finally
            {
                SelectObject(memoryDc, oldBitmap);
                DeleteDC(memoryDc);
                ReleaseDC(IntPtr.Zero, screenDc);
            }
        }

        private void OnPetMouseDown(object sender, MouseEventArgs e)
        {
            if (e.Button == MouseButtons.Right)
            {
                _menu.Show(Cursor.Position);
                return;
            }
            if (e.Button != MouseButtons.Left) return;
            _dragging = true;
            _dragMoved = false;
            _dragCursorStart = Cursor.Position;
            _dragWindowStart = Location;
            Capture = true;
        }

        private void OnPetMouseMove(object sender, MouseEventArgs e)
        {
            if (!_dragging) return;
            Point cursor = Cursor.Position;
            int dx = cursor.X - _dragCursorStart.X;
            int dy = cursor.Y - _dragCursorStart.Y;
            if (Math.Abs(dx) + Math.Abs(dy) > 4) _dragMoved = true;
            Location = ClampToScreens(new Point(_dragWindowStart.X + dx, _dragWindowStart.Y + dy), Width, Height);
            RenderCurrentFrame();
        }

        private void OnPetMouseUp(object sender, MouseEventArgs e)
        {
            if (e.Button != MouseButtons.Left) return;
            _dragging = false;
            Capture = false;
            if (!_dragMoved)
            {
                ToggleAssistant();
                if (!_agentBusy) PlayOneShot("waving", 1);
            }
            SaveSettings();
        }

        private void ToggleAssistant()
        {
            if (_assistantBubble == null || _assistantBubble.IsDisposed) return;
            _assistantBubble.ToggleVisible();
        }

        internal void SetAgentState(string state)
        {
            if (InvokeRequired)
            {
                BeginInvoke(new Action<string>(SetAgentState), state);
                return;
            }

            string normalized = (state ?? string.Empty).Trim().ToLowerInvariant();
            if (normalized == "running")
            {
                _agentBusy = true;
                PlayState("running", false, 0);
            }
            else if (normalized == "review")
            {
                _agentBusy = true;
                PlayState("review", false, 0);
            }
            else if (normalized == "waiting")
            {
                _agentBusy = true;
                PlayState("waiting", false, 0);
            }
            else if (normalized == "failed")
            {
                _agentBusy = false;
                PlayOneShot("failed", 1);
            }
            else if (normalized == "success" || normalized == "done")
            {
                _agentBusy = false;
                PlayOneShot("waving", 1);
            }
            else if (normalized == "idle")
            {
                _agentBusy = false;
                PlayState("idle", false, 0);
                ScheduleNextAutoAction();
            }
        }

        internal void SetAssistantVisible(bool visible)
        {
            if (InvokeRequired)
            {
                BeginInvoke(new Action<bool>(SetAssistantVisible), visible);
                return;
            }
            _assistantVisible = visible;
            if (visible && _walking)
            {
                _walking = false;
                if (!_agentBusy) PlayState("idle", false, 0);
            }
            if (!visible) ScheduleNextAutoAction();
        }

        internal void RequestExit()
        {
            if (InvokeRequired)
            {
                BeginInvoke(new Action(RequestExit));
                return;
            }
            if (_isExiting) return;
            _isExiting = true;
            _tray.Visible = false;
            try
            {
                if (_assistantBubble != null && !_assistantBubble.IsDisposed) _assistantBubble.Shutdown();
            }
            finally
            {
                // Stop the owned backend before the desktop window disappears.  OnPetClosed
                // repeats this idempotently as a final safety net for every other close path.
                if (_agentBackend != null) _agentBackend.Dispose();
                Hide();
                Close();
            }
        }

        private void SetScale(float scale)
        {
            Point center = new Point(Left + Width / 2, Top + Height / 2);
            _settings.Scale = scale;
            BuildFrames();
            int width = Math.Max(1, (int)Math.Round(DisplayCellWidth * scale));
            int height = Math.Max(1, (int)Math.Round(DisplayCellHeight * scale));
            ClientSize = new Size(width, height);
            Location = ClampToScreens(new Point(center.X - width / 2, center.Y - height / 2), width, height);
            UpdateScaleChecks();
            RenderCurrentFrame();
            SaveSettings();
        }

        private void ApplyClickThrough()
        {
            if (!IsHandleCreated) return;
            int style = GetWindowLong(Handle, GwlExStyle);
            if (_settings.ClickThrough) style |= WsExTransparent;
            else style &= ~WsExTransparent;
            SetWindowLong(Handle, GwlExStyle, style);
            if (_settings.ClickThrough)
                _tray.ShowBalloonTip(2500, "绫音已开启鼠标穿透", "双击右下角托盘里的绫音图标即可恢复。", ToolTipIcon.Info);
        }

        private static bool IsStartupEnabled()
        {
            using (RegistryKey key = Registry.CurrentUser.OpenSubKey("Software\\Microsoft\\Windows\\CurrentVersion\\Run", false))
                return key != null && key.GetValue("LingyinDesktopPet") != null;
        }

        private static void SetStartupEnabled(bool enabled)
        {
            using (RegistryKey key = Registry.CurrentUser.OpenSubKey("Software\\Microsoft\\Windows\\CurrentVersion\\Run", true))
            {
                if (key == null) return;
                if (enabled) key.SetValue("LingyinDesktopPet", "\"" + Application.ExecutablePath + "\"");
                else key.DeleteValue("LingyinDesktopPet", false);
            }
        }

        private void SaveSettings()
        {
            try { _settings.Save(Left, Top); } catch { }
        }

        private void OnPetClosing(object sender, FormClosingEventArgs e)
        {
            _isExiting = true;
            _tray.Visible = false;
            if (_assistantBubble != null && !_assistantBubble.IsDisposed) _assistantBubble.Shutdown();
        }

        private void OnPetClosed(object sender, FormClosedEventArgs e)
        {
            SaveSettings();
            _timer.Stop();
            try
            {
                if (_assistantBubble != null) _assistantBubble.Shutdown();
            }
            finally
            {
                if (_agentBackend != null) _agentBackend.Dispose();
            }
            _tray.Visible = false;
            _tray.Dispose();
            ClearFrames();
            if (_atlas != null) _atlas.Dispose();
        }
    }
}
