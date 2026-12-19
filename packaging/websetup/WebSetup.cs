// Flicker web installer: a small program that downloads the newest Flicker installer
// from the project's GitHub releases, checks it, and starts it.
//
// Built by scripts/build_websetup.py with the C# compiler that ships with Windows
// (.NET Framework 4.x), so it runs on any Windows 10/11 PC with nothing else installed.
//
//   Flicker-web-setup.exe                 normal run
//   Flicker-web-setup.exe --repo o/name   use another GitHub repository (testing)

using System;
using System.Collections;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

[assembly: AssemblyTitle("Flicker web installer")]
[assembly: AssemblyProduct("Flicker")]
[assembly: AssemblyDescription("Downloads and installs the latest Flicker")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

namespace FlickerWebSetup
{
    class Release
    {
        public string Tag, AssetName, Url, Sha256;
        public long Size;
    }

    static class GitHub
    {
        public const string DefaultRepo = "ryxn3/flicker";
        static readonly Regex InstallerName = new Regex(@"^Flicker-[0-9][^/\\]*-setup\.exe$",
                                                        RegexOptions.IgnoreCase);

        public static WebClient Client()
        {
            var wc = new WebClient();
            wc.Headers[HttpRequestHeader.UserAgent] = "Flicker-Setup";
            return wc;
        }

        // Latest published (non-draft, non-prerelease) release and its installer asset.
        public static Release Latest(string repo)
        {
            string json;
            using (var wc = Client())
            {
                wc.Headers[HttpRequestHeader.Accept] = "application/vnd.github+json";
                try
                {
                    json = wc.DownloadString("https://api.github.com/repos/" + repo + "/releases/latest");
                }
                catch (WebException ex)
                {
                    var resp = ex.Response as HttpWebResponse;
                    if (resp != null && resp.StatusCode == HttpStatusCode.NotFound)
                        throw new SetupError("No Flicker release has been published yet.");
                    if (resp != null && (int)resp.StatusCode == 403)
                        throw new SetupError("GitHub is limiting requests from this network right now. " +
                                             "Try again in a few minutes.");
                    throw new SetupError("Couldn't reach GitHub. Check your internet connection.\n\n" + ex.Message);
                }
            }
            var data = new JavaScriptSerializer().DeserializeObject(json) as Dictionary<string, object>;
            if (data == null) throw new SetupError("GitHub sent an unexpected answer.");
            var assets = data.ContainsKey("assets") ? data["assets"] as IEnumerable : null;
            if (assets != null)
            {
                foreach (var item in assets)
                {
                    var a = item as Dictionary<string, object>;
                    if (a == null) continue;
                    string name = Str(a, "name");
                    if (!InstallerName.IsMatch(name)) continue;
                    var r = new Release();
                    r.Tag = Str(data, "tag_name");
                    r.AssetName = name;
                    r.Url = Str(a, "browser_download_url");
                    r.Size = a.ContainsKey("size") ? Convert.ToInt64(a["size"]) : -1;
                    string digest = Str(a, "digest");      // "sha256:<hex>" on current GitHub
                    if (digest.StartsWith("sha256:", StringComparison.OrdinalIgnoreCase))
                        r.Sha256 = digest.Substring(7).ToLowerInvariant();
                    if (!r.Url.StartsWith("https://github.com/" + repo + "/releases/download/",
                                          StringComparison.OrdinalIgnoreCase))
                        throw new SetupError("The release's download link isn't on GitHub.");
                    return r;
                }
            }
            throw new SetupError("The newest Flicker release (" + Str(data, "tag_name") +
                                 ") has no Windows installer attached.");
        }

        static string Str(Dictionary<string, object> d, string key)
        {
            object v;
            return d.TryGetValue(key, out v) && v != null ? v.ToString() : "";
        }
    }

    class SetupError : Exception
    {
        public SetupError(string message) : base(message) { }
    }

    class MainForm : Form
    {
        readonly string repo;
        readonly Label title = new Label();
        readonly Label status = new Label();
        readonly ProgressBar bar = new ProgressBar();
        readonly Button cancel = new Button();
        WebClient download;
        Release release;
        string target;
        bool cancelled;

        public MainForm(string repo)
        {
            this.repo = repo;
            Text = "Flicker Setup";
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            AutoScaleMode = AutoScaleMode.Dpi;
            AutoScaleDimensions = new SizeF(96f, 96f);
            ClientSize = new Size(440, 150);
            Font = new Font("Segoe UI", 9f);
            try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }

            title.Text = "Installing Flicker";
            title.Font = new Font("Segoe UI Semibold", 13f);
            title.SetBounds(20, 16, 400, 30);
            status.Text = "Looking for the newest version...";
            status.SetBounds(20, 52, 400, 20);
            bar.SetBounds(20, 78, 400, 18);
            bar.Style = ProgressBarStyle.Marquee;
            cancel.Text = "Cancel";
            cancel.SetBounds(330, 110, 90, 28);
            cancel.Click += delegate { Close(); };
            CancelButton = cancel;
            Controls.AddRange(new Control[] { title, status, bar, cancel });

            Shown += delegate { ThreadPool.QueueUserWorkItem(delegate { FindRelease(); }); };
            FormClosing += delegate
            {
                cancelled = true;
                if (download != null) download.CancelAsync();
            };
        }

        void Ui(Action a)
        {
            if (IsDisposed) return;
            try { BeginInvoke(a); } catch (InvalidOperationException) { }
        }

        void FindRelease()
        {
            try
            {
                release = GitHub.Latest(repo);
                Ui(StartDownload);
            }
            catch (SetupError ex) { Ui(delegate { Fail(ex.Message); }); }
            catch (Exception ex) { Ui(delegate { Fail("Something went wrong: " + ex.Message); }); }
        }

        void StartDownload()
        {
            if (cancelled) return;
            string dir = Path.Combine(Path.GetTempPath(), "FlickerWebSetup");
            Directory.CreateDirectory(dir);
            foreach (var old in Directory.GetFiles(dir, "Flicker-*-setup.exe"))
                TryDelete(old);                         // left by an earlier, interrupted run
            target = Path.Combine(dir, release.AssetName);
            title.Text = "Installing Flicker " + release.Tag.TrimStart('v');
            status.Text = "Downloading " + Mb(0) + " of " + Mb(release.Size) + "...";
            bar.Style = ProgressBarStyle.Continuous;
            bar.Value = 0;

            download = GitHub.Client();
            download.DownloadProgressChanged += (s, e) =>
            {
                long total = release.Size > 0 ? release.Size : e.TotalBytesToReceive;
                if (total > 0) bar.Value = (int)Math.Min(100, e.BytesReceived * 100 / total);
                status.Text = "Downloading " + Mb(e.BytesReceived) + " of " + Mb(total) + "...";
            };
            download.DownloadFileCompleted += Downloaded;
            download.DownloadFileAsync(new Uri(release.Url), target);
        }

        void Downloaded(object sender, AsyncCompletedEventArgs e)
        {
            download.Dispose();
            download = null;
            if (e.Cancelled || cancelled) { TryDelete(target); return; }
            if (e.Error != null)
            {
                TryDelete(target);
                Fail("The download failed. Check your internet connection and try again.\n\n" + e.Error.Message);
                return;
            }
            status.Text = "Checking the download...";
            bar.Style = ProgressBarStyle.Marquee;
            cancel.Enabled = false;
            ThreadPool.QueueUserWorkItem(delegate
            {
                string problem = Verify(target, release);
                Ui(delegate
                {
                    if (problem != null) { TryDelete(target); Fail(problem); }
                    else Launch();
                });
            });
        }

        static string Verify(string path, Release r)
        {
            long size = new FileInfo(path).Length;
            if (r.Size > 0 && size != r.Size)
                return "The download is incomplete (" + size + " of " + r.Size + " bytes). Please try again.";
            if (r.Sha256 == null) return null;          // older GitHub answers carry no digest
            using (var sha = SHA256.Create())
            using (var f = File.OpenRead(path))
            {
                string hex = BitConverter.ToString(sha.ComputeHash(f)).Replace("-", "").ToLowerInvariant();
                return hex == r.Sha256 ? null
                    : "The downloaded installer doesn't match the published file, so it wasn't started. " +
                      "Please try again.";
            }
        }

        void Launch()
        {
            Hide();
            try
            {
                using (var p = Process.Start(new ProcessStartInfo(target) { UseShellExecute = true }))
                {
                    if (p != null) p.WaitForExit();
                }
            }
            catch (Win32Exception) { }                  // the user declined to run it
            TryDelete(target);
            Close();
        }

        void Fail(string message)
        {
            Hide();
            var answer = MessageBox.Show(message + "\n\nOpen the Flicker download page instead?",
                                         "Flicker Setup", MessageBoxButtons.YesNo, MessageBoxIcon.Warning);
            if (answer == DialogResult.Yes)
            {
                try { Process.Start("https://github.com/" + repo + "/releases/latest"); } catch { }
            }
            Close();
        }

        static string Mb(long bytes)
        {
            return (bytes / 1048576.0).ToString("0") + " MB";
        }

        // The installer can hold its own file open for a moment after it exits.
        static void TryDelete(string path)
        {
            if (path == null) return;
            for (int i = 0; i < 20; i++)
            {
                try { File.Delete(path); return; }
                catch (IOException) { Thread.Sleep(500); }
                catch (UnauthorizedAccessException) { Thread.Sleep(500); }
                catch { return; }
            }
        }
    }

    static class Program
    {
        [STAThread]
        static int Main(string[] args)
        {
            // .NET Framework apps built this way default to old TLS versions GitHub refuses.
            ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072;   // TLS 1.2
            string repo = GitHub.DefaultRepo;
            for (int i = 0; i + 1 < args.Length; i++)
                if (args[i] == "--repo") repo = args[i + 1];

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new MainForm(repo));
            return 0;
        }
    }
}
