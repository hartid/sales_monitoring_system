using System;
using System.IO;
using System.Diagnostics;
using System.Threading;
using System.Text;
using System.Reflection;
using System.Text.RegularExpressions;

partial class SalesMonitor {
    const string Compose = "compose --parallel 1 -p sales-monitor-desktop ";
    static void Copy(string from,string to) {
        File.Copy(Path.Combine(root,from),Path.Combine(root,to),true);
    }
    static void Install(int port, int mail) {
        Prepare(port);
        Copy("lite/compose.yml","docker-compose.yml");
        Copy("lite/health.json","grafana/dashboards/tech_system_health.json");
        Copy("lite/03_demo.sql","clickhouse/init/03_demo.sql");
        using(var plugin = Assembly.GetExecutingAssembly().GetManifestResourceStream("plugin.tgz"))
        using(var output = File.Create(Path.Combine(root,"lite/plugin.tgz"))) plugin.CopyTo(output);
        var path = Path.Combine(root,".env");
        var env = Regex.Replace(File.ReadAllText(path),@"(?m)^LITE_(PORT|MAIL)=.*\n?","");
        File.WriteAllText(path,env.TrimEnd()+"\nLITE_PORT="+port+"\nLITE_MAIL="+mail+"\n");
        File.WriteAllLines(Path.Combine(root,"addresses.txt"),new[]{"Portal "+Url(port),"Mailpit "+Url(mail)});
    }
    static void Main(string[] args) {
        Console.OutputEncoding=Encoding.UTF8;
        try {
            if(args.Length==1 && args[0]=="--check-package"){
                root=Path.Combine(Path.GetTempPath(),Guid.NewGuid().ToString());
                Install(Available(8100),Available(8300));
                Console.WriteLine(root);
                return;
            }
            string old=root;
            root=Path.Combine(Path.GetDirectoryName(old),"Lite");
            Directory.CreateDirectory(root);
            string bin=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),"Docker","Docker");
            docker=Path.Combine(bin,"resources","bin","docker.exe");
            if(!File.Exists(docker)) docker="docker.exe";
            Console.WriteLine("Sales Monitor Lite | Проверка Docker Desktop");
            if(!Run("info --format {{.ServerVersion}}",true)){
                var desktop=Path.Combine(bin,"Docker Desktop.exe");
                if(File.Exists(desktop)) Process.Start(desktop);
                for(int i=0;!Run("info --format {{.ServerVersion}}",true);i++){
                    if(i>=40) throw new Exception("Docker Desktop не отвечает. Проверьте свободное место и память.");
                    Thread.Sleep(3000);
                }
            }
            var saved=Path.Combine(root,"port.txt");
            int port;
            if(File.Exists(Path.Combine(root,"installed-1.2")) && File.Exists(saved) && int.TryParse(File.ReadAllText(saved),out port) && Ready(port)) {
                if(!Run(Compose+"exec -T portal-api python check.py"))
                    Console.WriteLine("Повторная настройка Grafana…");
                else {Open(port);return;}
            }
            if(File.Exists(Path.Combine(old,"docker-compose.yml"))){
                Console.WriteLine("Останавливаю полную версию EXE. Базы сохраняются.");
                root=old;
                if(!Run(Compose+"stop")) throw new Exception("Не удалось остановить полную версию.");
                root=Path.Combine(Path.GetDirectoryName(old),"Lite");
                if(!File.Exists(Path.Combine(root,".env")) && File.Exists(Path.Combine(old,".env")))
                    File.Copy(Path.Combine(old,".env"),Path.Combine(root,".env"));
            }
            port=Available(8100);
            Install(port,Available(8300));
            Console.WriteLine("Запуск Lite. При первой сборке нужен интернет.");
            if(!Run(Compose+"build portal-api") || !Run(Compose+"up -d --no-build --pull missing"))
                throw new Exception("Не удалось запустить контейнеры. Проверьте вывод Docker выше.");
            for(int i=0;!Ready(port);i++){
                if(i>=90) throw new Exception("Портал не отвечает.");
                Thread.Sleep(2000);
            }
            File.WriteAllText(Path.Combine(root,"installed-1.2"),"1.2");
            Open(port);
            if(!Run(Compose+"wait viewer-init") || !Run(Compose+"exec -T portal-api python check.py")){
                Run(Compose+"logs --tail 12 viewer-init grafana renderer");
                throw new Exception("Портал работает, но Grafana не ответила. Сохраните последние строки сообщений.");
            }
        } catch(Exception e) {
            Console.Error.WriteLine(e.Message);
            Console.Error.WriteLine("Нажмите Enter для выхода.");
            Environment.ExitCode=1;
            if(!Console.IsInputRedirected) Console.ReadLine();
        }
    }
    static void Open(int port) {
        Console.WriteLine(Url(port));
        Process.Start(new ProcessStartInfo(Url(port)){UseShellExecute=true});
    }
}
