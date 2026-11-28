using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Web.Script.Serialization;

// Only the official transport responses are synthetic. The workbench uses its normal subprocesses.
public static class QuotaFixture {
    public static void Main(string[] args) {
        var dir=Path.GetDirectoryName(System.Reflection.Assembly.GetExecutingAssembly().Location);
        Console.InputEncoding=new UTF8Encoding(false);
        Console.OutputEncoding=new UTF8Encoding(false);
        if(args.Contains("app-server")) {
            var json=new JavaScriptSerializer();
            string line;
            while((line=Console.ReadLine())!=null) {
                var query=json.Deserialize<System.Collections.Generic.Dictionary<string,object>>(line);
                if(!query.ContainsKey("id")) continue;
                object answer=new {};
                string method=(string)query["method"];
                if(method=="account/read") answer=new {account=new {type="chatgpt",id="ci-provider"}};
                if(method=="account/rateLimits/read") answer=new {rateLimits=new {limitId="codex",
                    primary=new {usedPercent=File.Exists(Path.Combine(dir,"available"))?5:100,resetsAt=1}}};
                Console.WriteLine(json.Serialize(new {id=query["id"],result=answer}));
                Console.Out.Flush();
            }
        } else if(args.Contains("exec")) {
            Console.In.ReadToEnd();
            File.AppendAllText(Path.Combine(dir,"exec-count"),"1\n");
            var json=new JavaScriptSerializer();
            if(File.Exists(Path.Combine(dir,"reject-once"))) {
                File.Delete(Path.Combine(dir,"available"));
                File.Delete(Path.Combine(dir,"reject-once"));
                Console.WriteLine(json.Serialize(new {type="turn.failed",error=new {message="usage_limit_reached"}}));
                Environment.Exit(1);
            }
            Console.WriteLine(json.Serialize(new {type="item.completed",item=new {type="agent_message",text="resumed-reply"}}));
            Console.WriteLine(json.Serialize(new {type="turn.completed"}));
        }
    }
}

