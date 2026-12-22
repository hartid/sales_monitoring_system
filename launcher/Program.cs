using System;
using System.IO;
using System.IO.Compression;
using System.Diagnostics;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Security.Cryptography;

partial class SalesMonitor {
    static string root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "SalesMonitor", "v1");
    static string docker;
    static string Url(int port) { return "http://127.0.0.1:" + port; }

    static bool Ready(int port) {
        try {
            using (var client = new LocalClient()) {
                return client.DownloadString(Url(port) + "/").Contains("/ui/app.js")
                    && client.DownloadString(Url(port) + "/health").Contains("\"ok\"");
            }
        } catch (WebException) { return false; }
    }

    class LocalClient : WebClient {
        protected override WebRequest GetWebRequest(Uri uri) {
            var r = (HttpWebRequest)base.GetWebRequest(uri);
            r.Proxy = null;
            r.AllowAutoRedirect = false;
            r.Timeout = r.ReadWriteTimeout = 1500;
            return r;
        }
    }

    static int Available(int preferred) {
        for (int i = preferred; i < preferred + 90; i++) {
            var listener = new TcpListener(IPAddress.Loopback, i);
            try { listener.Start(); return i; }
            catch (SocketException) {}
            finally { listener.Stop(); }
        }
        throw new Exception("Нет свободного порта около " + preferred);
    }

    static string Secret() {
        var bytes = new byte[32];
        using (var rng = RandomNumberGenerator.Create()) rng.GetBytes(bytes);
        return BitConverter.ToString(bytes).Replace("-", "");
    }

    static void Prepare(int port) {
        Directory.CreateDirectory(root);
        using (var zip = new ZipArchive(Assembly.GetExecutingAssembly().GetManifestResourceStream("project.zip"))) {
            foreach (var e in zip.Entries) {
                if (e.Name.Length == 0) continue;
                string path = Path.GetFullPath(Path.Combine(root,e.FullName));
                if (!path.StartsWith(root + Path.DirectorySeparatorChar)) throw new InvalidDataException();
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                e.ExtractToFile(path,true);
            }
        }
        var envPath = Path.Combine(root,".env");
        bool fresh = !File.Exists(envPath);
        var env = File.ReadAllText(fresh ? envPath+".example" : envPath);
        if (fresh) {
            foreach (string key in new[]{"RENDER_TOKEN","JWT_SECRET","GRAFANA_ADMIN_PASSWORD","GRAFANA_VIEWER_PASSWORD"})
                env = Regex.Replace(env, "(?m)^"+key+"=.*", key+"="+Secret());
        }
        int ingest = Available(8000);
        env = Regex.Replace(env, "(?m)^INGEST_PUBLIC_URL=.*", "INGEST_PUBLIC_URL="+Url(ingest));
        env = Regex.Replace(env, "(?m)^PORTAL_PUBLIC_URL=.*", "PORTAL_PUBLIC_URL="+Url(port));
        File.WriteAllText(envPath,env);
        var names = new[]{"PORTAL_PUBLISH_PORT","INGEST_PUBLISH_PORT","MAILPIT_UI_PORT","AIRFLOW_PUBLISH_PORT"};
        var ports = new[]{port,ingest,Available(8300),Available(8400)};
        var compose = Path.Combine(root,"docker-compose.yml");
        var lines = File.ReadAllLines(compose);
        for (int n=0;n<lines.Length;n++) {
            string line = lines[n];
            if (!line.TrimStart().StartsWith("ports:")) continue;
            lines[n]="";
            for(int j=0;j<names.Length;j++) {
                if (!line.Contains(names[j])) continue;
                lines[n]="    ports: [\"127.0.0.1:"+ports[j]+line.Substring(line.LastIndexOf(":${",StringComparison.Ordinal));
            }
        }
        File.WriteAllLines(compose,lines);
        File.WriteAllText(Path.Combine(root,"port.txt"),port.ToString());
        File.WriteAllLines(Path.Combine(root,"addresses.txt"),new[]{"Portal "+Url(port),"Ingest "+Url(ingest),"Mailpit "+Url(ports[2]),"Airflow "+Url(ports[3])});
    }

    static bool Run(string args, bool quiet=false) {
        var info = new ProcessStartInfo(docker,args) {UseShellExecute=false,WorkingDirectory=root,
            RedirectStandardOutput=quiet,RedirectStandardError=quiet};
        using(var p=Process.Start(info)) {
            if(quiet && !p.WaitForExit(6000)) {p.Kill();return false;}
            p.WaitForExit();
            return p.ExitCode==0;
        }
    }

    #if !LITE
    static void Main(string[] args) {
        Console.OutputEncoding = Encoding.UTF8;
        try {
            if(args.Length==1 && args[0]=="--check-package") {
                root=Path.Combine(Path.GetTempPath(),Guid.NewGuid().ToString());
                Prepare(Available(8100));
                Console.WriteLine(root);
                return;
            }
            int port=8100;
            var saved=Path.Combine(root,"port.txt");
            if(File.Exists(saved)) port=int.Parse(File.ReadAllText(saved));
            if(!Ready(port)) {
                Console.WriteLine("Проверяю Docker Desktop…");
                var bin=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),"Docker","Docker");
                docker=Path.Combine(bin,"resources","bin","docker.exe");
                if(!File.Exists(docker)) docker="docker.exe";
                Directory.CreateDirectory(root);
                if(!Run("info --format {{.ServerVersion}}",true)) {
                    var desktop=Path.Combine(bin,"Docker Desktop.exe");
                    if(File.Exists(desktop)) Process.Start(desktop);
                    for(int i=0;!Run("info --format {{.ServerVersion}}",true);i++){
                        if(i>=45) throw new Exception("Запустите Docker Desktop в режиме Linux и повторите.");
                        Thread.Sleep(3000);
                    }
                }
                port=Available(8100);
                Prepare(port);
                Console.WriteLine("Запуск. При первом запуске будут скачаны образы Docker.");
                if(!Run("compose -p sales-monitor-desktop up -d --build"))
                    throw new Exception("Проверьте сообщение Docker выше и подключение к интернету.");
                for(int i=0;!Ready(port);i++) {
                    if(i>=90) throw new Exception("Портал не ответил. Проверьте Docker Desktop.");
                    Thread.Sleep(2000);
                }
            }
            Console.WriteLine(Url(port));
            Process.Start(new ProcessStartInfo(Url(port)){UseShellExecute=true});
        } catch(Exception e) {
            Console.Error.WriteLine(e.Message);
            Console.Error.WriteLine("Требуется Docker Desktop с Linux containers. Нажмите Enter для выхода.");
            Environment.ExitCode=1;
            if(!Console.IsInputRedirected) Console.ReadLine();
        }
    }
#endif
}
