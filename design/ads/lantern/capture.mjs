// Frames of index.html.  node capture.mjs stills 1.0 4.2 ...   |   node capture.mjs all
// PLAYWRIGHT = path to a playwright-core folder
import {createRequire} from "node:module"; import http from "node:http"; import fs from "node:fs"; import path from "node:path";
const here=import.meta.dirname, root=path.resolve(here,"../../.."), {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT||"playwright-core");
const type={".html":"text/html",".js":"text/javascript",".svg":"image/svg+xml",".json":"application/json",".jpg":"image/jpeg",".woff2":"font/woff2"};
const srv=http.createServer((q,r)=>{const f=path.join(root,decodeURIComponent(q.url.split("?")[0]));if(!f.startsWith(root)||!fs.existsSync(f)||fs.statSync(f).isDirectory()){r.writeHead(404);return r.end()}r.writeHead(200,{"content-type":type[path.extname(f)]||"application/octet-stream"});fs.createReadStream(f).pipe(r)});
await new Promise(r=>srv.listen(0,"127.0.0.1",r));
const still=process.argv[2]==="stills", ts=still?process.argv.slice(3).map(Number):Array.from({length:1200},(_,i)=>i/30), dir=path.join(here,"out",still?"stills":"frames"); fs.mkdirSync(dir,{recursive:true});
const b=await chromium.launch({channel:"chrome",args:["--use-angle=gl-egl","--enable-gpu","--ignore-gpu-blocklist"]}), n=Math.min(4,ts.length);
await Promise.all(Array.from({length:n},async(_,k)=>{const p=await b.newPage({viewport:{width:1080,height:1920}});p.on("pageerror",e=>{console.log("PAGE ERROR",e.stack);process.exit(1)});
 await p.goto(`http://127.0.0.1:${srv.address().port}/${path.relative(root,here)}/index.html?render`);await p.waitForFunction("window.ready",null,{timeout:30000});
 const A=+(process.env.FROM||0),Z=+(process.env.TO||ts.length);for(let i=k;i<Math.min(Z,ts.length);i+=n){if(i<A)continue;await p.evaluate(t=>seek(t),ts[i]);await p.screenshot({path:path.join(dir,still?ts[i].toFixed(2).padStart(5,"0")+".png":String(i).padStart(4,"0")+".jpg"),...(still?{}:{type:"jpeg",quality:97})})}}));
await b.close();srv.close();
