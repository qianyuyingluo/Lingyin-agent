using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("绫音办公助手")]
[assembly: AssemblyProduct("绫音办公助手")]
[assembly: AssemblyDescription("绫音办公助手")]

namespace LingyinInstaller
{
    internal static class Program
    {
        private const string AppName = "绫音办公助手";
        private const string MainExecutable = "LingyinOfficeAssistant.exe";
        private const string ShortcutName = AppName + ".lnk";
        private const string LegacyShortcutName = "绫音桌宠办公助手.lnk";
        private const string UninstallKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\LingyinDesktopPet";
        private const string StartupKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
        private const string StartupValue = "LingyinDesktopPet";

        [STAThread]
        private static void Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            if (args.Length > 0 && string.Equals(args[0], "--self-test", StringComparison.OrdinalIgnoreCase))
            {
                Stream payload = Assembly.GetExecutingAssembly().GetManifestResourceStream("LingyinPayload");
                if (payload == null) Environment.Exit(2);
                using (payload)
                using (ZipArchive archive = new ZipArchive(payload, ZipArchiveMode.Read))
                {
                    if (archive.GetEntry(MainExecutable) == null) Environment.Exit(2);
                }
                return;
            }
            if (args.Length > 0 && string.Equals(args[0], "--uninstall", StringComparison.OrdinalIgnoreCase))
            {
                Uninstall();
                return;
            }
            Application.Run(new InstallerForm());
        }

        internal static void Install(string target, bool desktopShortcut)
        {
            if (string.IsNullOrWhiteSpace(target)) throw new InvalidOperationException("请选择安装目录。");
            target = Path.GetFullPath(target);
            Directory.CreateDirectory(target);
            StopRunningApp();

            Assembly assembly = Assembly.GetExecutingAssembly();
            using (Stream payload = assembly.GetManifestResourceStream("LingyinPayload"))
            {
                if (payload == null) throw new InvalidOperationException("安装包内缺少程序文件。");
                using (ZipArchive archive = new ZipArchive(payload, ZipArchiveMode.Read))
                {
                    foreach (ZipArchiveEntry entry in archive.Entries)
                    {
                        string destination = Path.GetFullPath(Path.Combine(target, entry.FullName));
                        if (!destination.StartsWith(target.TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
                            throw new InvalidDataException("安装包包含不安全路径。");
                        if (string.IsNullOrEmpty(entry.Name))
                        {
                            Directory.CreateDirectory(destination);
                            continue;
                        }
                        Directory.CreateDirectory(Path.GetDirectoryName(destination));
                        entry.ExtractToFile(destination, true);
                    }
                }
            }

            string appExe = Path.Combine(target, MainExecutable);
            DeleteIfExists(Path.Combine(target, "LingyinDesktopPet.exe"));
            UpdateStartupRegistration(appExe);
            string uninstaller = Path.Combine(target, "Uninstall.exe");
            File.Copy(Application.ExecutablePath, uninstaller, true);
            string startMenu = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), ShortcutName);
            DeleteIfExists(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), LegacyShortcutName));
            CreateShortcut(startMenu, appExe, target);
            string desktop = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), ShortcutName);
            DeleteIfExists(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), LegacyShortcutName));
            if (desktopShortcut) CreateShortcut(desktop, appExe, target);
            else if (File.Exists(desktop)) File.Delete(desktop);

            using (RegistryKey key = Registry.CurrentUser.CreateSubKey(UninstallKey))
            {
                key.SetValue("DisplayName", AppName);
                key.SetValue("DisplayVersion", "0.1.0");
                key.SetValue("Publisher", "Lingyin");
                key.SetValue("DisplayIcon", appExe);
                key.SetValue("InstallLocation", target);
                key.SetValue("UninstallString", "\"" + uninstaller + "\" --uninstall");
                key.SetValue("NoModify", 1, RegistryValueKind.DWord);
                key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
            }
        }

        private static void Uninstall()
        {
            DialogResult result = MessageBox.Show("确定卸载绫音办公助手吗？\n\n本机聊天记录和 API 设置将保留。", AppName, MessageBoxButtons.YesNo, MessageBoxIcon.Question);
            if (result != DialogResult.Yes) return;
            StopRunningApp();
            string target = Path.GetDirectoryName(Application.ExecutablePath);
            DeleteIfExists(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), ShortcutName));
            DeleteIfExists(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), LegacyShortcutName));
            DeleteIfExists(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), ShortcutName));
            DeleteIfExists(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), LegacyShortcutName));
            Registry.CurrentUser.DeleteSubKeyTree(UninstallKey, false);
            ProcessStartInfo cleanup = new ProcessStartInfo("cmd.exe", "/d /c ping 127.0.0.1 -n 3 >nul & rmdir /s /q \"" + target + "\"");
            cleanup.CreateNoWindow = true;
            cleanup.UseShellExecute = false;
            Process.Start(cleanup);
        }

        private static void StopRunningApp()
        {
            foreach (string name in new[] { "LingyinOfficeAssistant", "LingyinDesktopPet", "LingyinAgentBackend" })
            {
                foreach (Process process in Process.GetProcessesByName(name))
                {
                    try
                    {
                        process.CloseMainWindow();
                        if (!process.WaitForExit(2500)) process.Kill();
                    }
                    catch { }
                    finally { process.Dispose(); }
                }
            }
        }

        private static void CreateShortcut(string shortcutPath, string target, string workingDirectory)
        {
            Type shellType = Type.GetTypeFromProgID("WScript.Shell");
            object shell = Activator.CreateInstance(shellType);
            object shortcut = shellType.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { shortcutPath });
            Type shortcutType = shortcut.GetType();
            shortcutType.InvokeMember("TargetPath", BindingFlags.SetProperty, null, shortcut, new object[] { target });
            shortcutType.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, shortcut, new object[] { workingDirectory });
            shortcutType.InvokeMember("IconLocation", BindingFlags.SetProperty, null, shortcut, new object[] { target + ",0" });
            shortcutType.InvokeMember("Save", BindingFlags.InvokeMethod, null, shortcut, null);
        }

        private static void DeleteIfExists(string path)
        {
            if (File.Exists(path)) File.Delete(path);
        }

        private static void UpdateStartupRegistration(string appExe)
        {
            using (RegistryKey key = Registry.CurrentUser.OpenSubKey(StartupKey, true))
            {
                if (key != null && key.GetValue(StartupValue) != null)
                    key.SetValue(StartupValue, "\"" + appExe + "\"");
            }
        }

        private sealed class InstallerForm : Form
        {
            private readonly TextBox _target;
            private readonly CheckBox _desktop;
            private readonly Button _install;

            public InstallerForm()
            {
                Text = AppName;
                ClientSize = new Size(560, 250);
                MinimumSize = new Size(560, 288);
                MaximizeBox = false;
                StartPosition = FormStartPosition.CenterScreen;
                Font = new Font("Microsoft YaHei UI", 9.5f);

                Label title = new Label { Text = "安装绫音办公助手", Font = new Font(Font.FontFamily, 17f, FontStyle.Bold), AutoSize = true, Left = 28, Top = 24 };
                Label note = new Label { Text = "绫音办公助手和本地文档工具将安装到以下目录。", AutoSize = true, ForeColor = Color.FromArgb(88, 98, 120), Left = 30, Top = 65 };
                _target = new TextBox { Left = 30, Top = 100, Width = 420, Text = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "LingyinOfficeAssistant") };
                Button browse = new Button { Text = "浏览…", Left = 460, Top = 98, Width = 70, Height = 28 };
                browse.Click += delegate
                {
                    using (FolderBrowserDialog dialog = new FolderBrowserDialog())
                    {
                        dialog.SelectedPath = _target.Text;
                        if (dialog.ShowDialog(this) == DialogResult.OK) _target.Text = dialog.SelectedPath;
                    }
                };
                _desktop = new CheckBox { Text = "创建桌面快捷方式", Checked = true, AutoSize = true, Left = 30, Top = 145 };
                _install = new Button { Text = "安装", Left = 350, Top = 190, Width = 86, Height = 34 };
                Button cancel = new Button { Text = "取消", DialogResult = DialogResult.Cancel, Left = 444, Top = 190, Width = 86, Height = 34 };
                _install.Click += InstallClicked;
                AcceptButton = _install;
                CancelButton = cancel;
                Controls.AddRange(new Control[] { title, note, _target, browse, _desktop, _install, cancel });
            }

            private void InstallClicked(object sender, EventArgs e)
            {
                try
                {
                    _install.Enabled = false;
                    Cursor = Cursors.WaitCursor;
                    Install(_target.Text, _desktop.Checked);
                    DialogResult launch = MessageBox.Show("绫音办公助手安装完成。现在启动吗？", AppName, MessageBoxButtons.YesNo, MessageBoxIcon.Information);
                    if (launch == DialogResult.Yes) Process.Start(Path.Combine(Path.GetFullPath(_target.Text), MainExecutable));
                    Close();
                }
                catch (Exception ex)
                {
                    MessageBox.Show("安装失败：\n" + ex.Message, AppName, MessageBoxButtons.OK, MessageBoxIcon.Error);
                    _install.Enabled = true;
                }
                finally
                {
                    Cursor = Cursors.Default;
                }
            }
        }
    }
}
