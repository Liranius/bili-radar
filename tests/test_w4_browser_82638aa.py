"""W4 browser regression: a local status edit must not rebase a stale draft on a peer edit. Run in the project root with Python.
Requires both original runs, playwright-core under frontend, and Chrome (CHROME_PATH).
Uses the packaged frontend, a local server and private run copies.
"""
from archive_refs import archive_field
import os, sys, json, threading, time, tempfile, subprocess, shutil
from pathlib import Path
from bili_radar.web.app import create_app
import uvicorn, socket

origin=Path.cwd()
refs=[archive_field("m4"),archive_field("ai")]
code=r"""import {chromium} from 'playwright-core'
import fs from 'node:fs'
import path from 'node:path'
const env=process.env, browser=await chromium.launch({executablePath:env.CHROME_PATH,headless:true})
const issues=[]
function check(ok,id,issue){if(!ok) issues.push(id+" "+issue)}
try {
for (const [i,id] of JSON.parse(env.REVIEW_NAMES).entries()){
 const ctx=await browser.newContext({viewport:{width:1440,height:1050}}); const page=await ctx.newPage()
 page.setDefaultTimeout(13500)
 const screen=async name=>await page.screenshot({path:path.join(env.SHOTS_DIR,'run'+i+'-'+name+'.png'),fullPage:true})
 const save=async name=>{
  const [f]=await Promise.all([page.waitForEvent('download'),page.getByRole('link',{name,exact:true}).click()])
  return fs.readFileSync(await f.path(),'utf8')
 }
 await page.goto(env.WEB_BASE+'/?token=w4#/runs/'+id+'/agent',{waitUntil:'networkidle'})
 const peer=await ctx.newPage()
 await peer.goto(page.url(),{waitUntil:'networkidle'})
 const poll=async(p)=>{const r=await p.waitForResponse(r=>r.url().endsWith('/agent') && r.request().method()==='GET');await r.finished();await p.waitForTimeout(200);return (await r.json()).curation}
 const put=async(p,k,name='保存备注')=>{
  const btn=p.getByRole('button',{name,exact:true}).nth(k)
  if(await btn.isDisabled())return {status:'disabled'}
  const [r]=await Promise.all([p.waitForResponse(r=>r.request().method()==='PUT'),btn.click()])
  const v=await r.json()
  return {status:r.status(),sent:r.request().headers()['if-match']??'none',revision:v?.record?.revision,note:v?.record?.note}
 }
 const field=(p,k)=>p.getByPlaceholder('选题备注').nth(k)
 for(const k of [0,1]){
  if(k===1){
   await field(page,k).fill('已有旧备注')
   const v=await put(page,k)
   if(v.status!==200) throw Error('could not seed')
   await peer.reload({waitUntil:'networkidle'})
   await poll(page)
  }
  const draft='窗口甲草稿'+k, saved='窗口乙已保存'+k
  await field(page,k).fill(draft)
  await field(peer,k).fill(saved)
  const w=await put(peer,k)
  if(w.status!==200)throw Error('setup failed: '+JSON.stringify(w))
  const current=await poll(page)
  if(!Object.values(current).some(v=>v.note===saved))throw Error('missed peer write')

  const visible=await field(page,k).inputValue()
  const active=page.getByRole('button',{name:'采用',exact:true}).nth(k)
  const confirm=page.getByRole('button',{name:'保存备注',exact:true}).nth(k)
  await active.click({trial:true})
  const adopt=await put(page,k,'采用')
  await confirm.click({trial:true})
  const afterStatus=await field(page,k).inputValue()
  const csv1=await save('导出 CSV')
  const note=await put(page,k)
  const csv2=await save('导出 CSV')
  const after=await field(page,k).inputValue()
  const info={run:id,base:k,peer:w,adopt,save:note,preservedBeforeSave:csv1.includes(saved),preservedAfterSave:csv2.includes(saved),staleSaved:csv2.includes(draft),draftVisible:after===draft}
  console.log(JSON.stringify(info))
  check(w.revision===k+1 && visible===draft && afterStatus===draft && csv1.includes(saved),id,'setup or note preservation failure for revision '+k)
  check(note.status===409 && csv2.includes(saved) && !csv2.includes(draft) && after===draft,id,'stale note overwrote peer or conflict not reported, initial revision '+k)
  if(k===0)await screen('after-peer-adopt')
 }
 await peer.close()
 await ctx.close()
}
}finally{await browser.close()}
if(issues.length)throw Error(issues.join('\n'))"""

def test_w4_stale_draft_then_status_then_save():
    with tempfile.TemporaryDirectory(prefix="review-w4-browser-",ignore_cleanup_errors=True) as tmp:
        root=Path(tmp)
        for ref in refs:
            shutil.copytree(origin/'data/runs'/ref,root/'runs'/ref)
        app=create_app(runs_dir=root/'runs',state_dir=root/'state',gui_dir=root/'gui',token='w4',test_mode=True)
        ss=socket.socket()
        ss.bind(('127.0.0.1',0))
        server=uvicorn.Server(uvicorn.Config(app,log_level='error'))
        th=threading.Thread(target=lambda:server.run(sockets=[ss]),daemon=True)
        th.start()
        try:
            for _ in range(300):
                if server.started:break
                time.sleep(.03)
            assert server.started
            chrome=Path(os.environ.get('LOCALAPPDATA',''))/'ms-playwright/chromium-1255/chrome-win64/chrome.exe'
            env=dict(os.environ,WEB_BASE='http://127.0.0.1:'+str(ss.getsockname()[1]),
                     REVIEW_PYTHON=sys.executable,REVIEW_RUNS=str(root/'runs'),REVIEW_NAMES=json.dumps(refs),
                     CHROME_PATH=os.environ.get('CHROME_PATH',str(chrome)),SHOTS_DIR=os.environ.get('W4_CAPTURE_DIR',str(root)))
            cp=subprocess.run(['node','--input-type=module','-'],cwd=origin/'frontend',input=code,
                              env=env,encoding='utf8',errors='replace',capture_output=True,timeout=150)
            print(cp.stdout)
            assert cp.returncode==0, cp.stderr[-1500:]
        finally:
            server.should_exit=True
            th.join(timeout=4)
            app.state.tasks.shutdown()

if __name__=='__main__':
    test_w4_stale_draft_then_status_then_save()
