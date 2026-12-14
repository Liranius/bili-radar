"""Offline W4 browser check. Run in the project root with Python.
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
import {execFileSync} from 'node:child_process'
import path from 'node:path'
const env=process.env, browser=await chromium.launch({executablePath:env.CHROME_PATH,headless:true})
const issues=[]
function check(ok,id,issue){if(!ok) issues.push(id+" "+issue)}
try {
for (const [i,id] of JSON.parse(env.REVIEW_NAMES).entries()){
 const ctx=await browser.newContext({viewport:{width:1440,height:1050}}); const page=await ctx.newPage()
 page.setDefaultTimeout(13500)
 let dialogs=0
 page.on('dialog',async d=>{dialogs++;await d.accept()})
 const button=s=>page.getByRole('button',{name:s,exact:true}).first()
 const ready=async()=>await page.getByPlaceholder('选题备注').first().waitFor()
 const stage=async(name,stat)=>{await button(name).click();await page.getByText(stat,{exact:true}).waitFor();await ready()}
 const screen=async name=>await page.screenshot({path:path.join(env.SHOTS_DIR,'run'+i+'-'+name+'.png'),fullPage:true})
 const row=page.getByPlaceholder('选题备注').first()
 const err=async()=>await page.locator('.state.error').allInnerTexts()
 const state=async()=>await page.locator('.card .pill').first().innerText()
 const update=async s=>{
  const [r]=await Promise.all([page.waitForResponse(r=>r.request().method()==='PUT'&&r.url().includes('/curation/')),button(s).click()])
  await page.waitForTimeout(440);await ready()
  return [r.status(),(await r.json()).record?.note]
 }
 const save=async name=>{
  const [f]=await Promise.all([page.waitForEvent('download'),page.getByRole('link',{name,exact:true}).click()])
  return fs.readFileSync(await f.path(),'utf8')
 }
 await page.goto(env.WEB_BASE+'/?token=w4#/runs/'+id+'/agent',{waitUntil:'networkidle'})
 await ready();console.log(id,'init',await err())
 const dir=path.join(env.REVIEW_RUNS,id,'analysis','out')
 const back=new Map(fs.readdirSync(dir).filter(x=>x.endsWith('.json')).map(f=>[path.join(dir,f),fs.readFileSync(path.join(dir,f))]))


 const summary=async()=>await page.locator('.card p.muted').first().innerText()

 const poll=async()=>{const r=await page.waitForResponse(r=>r.url().endsWith('/agent')&&r.request().method()==='GET');await r.finished();await page.waitForTimeout(220)}
 const put=async(k,name)=>{
  const [r]=await Promise.all([page.waitForResponse(r=>r.request().method()==='PUT'),page.getByRole('button',{name,exact:true}).nth(k).click()])
  const v=await r.json()
  return {status:r.status(),sent:r.request().headers()['if-match']??'none',revision:v?.record?.revision,note:v?.record?.note}
 }
 const field=k=>page.getByPlaceholder('选题备注').nth(k)
 for(const k of [0,1]){
  if(k===1){
   await field(k).fill('原始备注')
   if((await put(k,'保存备注')).status!==200)throw Error('Failed to seed')
   await page.reload({waitUntil:'networkidle'})
  }
  const draft='本窗口未保存的备注'+k
  await field(k).fill(draft)
  const adopted=await put(k,'采用')
  if(adopted.status!==200)throw Error('Could not change status')
  await poll()
  const note=await put(k,'保存备注')
  const csv=await save('导出 CSV')
  console.log('own status first',k,adopted,'save',note,'csv?',csv.includes(draft))
  check(csv.includes(draft)&&note.status===200,id,'own status change blocked subsequent note save '+k)
  if(k===0)await screen('self-update')
  await page.reload({waitUntil:'networkidle'})
 }
 const keys=[...back.keys()]
 const cli=(...args)=>execFileSync(env.REVIEW_PYTHON,['-B','-m','bili_radar','analyze',...args,'--run-dir',id,'--runs-dir',env.REVIEW_RUNS,'--quiet'],{cwd:path.resolve('..'),encoding:'utf8',timeout:45000})
 const name=k=>path.basename(keys[k],'.json')
 for(const f of keys)fs.unlinkSync(f)
 await stage('生成任务书','任务书已生成')
 for(const [f,bytes] of back)fs.writeFileSync(f,f===keys[0]?'{}':bytes)
 await page.getByText('可收集',{exact:true}).waitFor()
 await stage('收集校验','收集校验完成')
 for(const f of keys)fs.unlinkSync(f)
 cli('--emit-jobs')
 fs.writeFileSync(keys[1],'{}')
 fs.writeFileSync(keys[2],back.get(keys[2]))
 cli('--collect')
 const stageInfo=JSON.parse(fs.readFileSync(path.join(env.REVIEW_RUNS,id,'manifest.json'),'utf8')).stages.analyze_collect
 if(stageInfo.accepted!==1||stageInfo.rejected!==1)throw Error('Expected one accepted and one rejected in second batch')
 await page.reload({waitUntil:'networkidle'});await ready()
 const card=page.locator('.card').filter({hasText:'拒绝记录'})
 const shown=await card.locator('li code').allTextContents()
 console.log('current batch',await summary(),'expected only',name(1),'visible',shown)
 check(shown.length===1&&shown[0]===name(1),id,'Previous rejection shown in current batch')
 await screen('rejected')
 await ctx.close()
}
}finally{await browser.close()}
if(issues.length)throw Error(issues.join('\n'))"""

def test_w4_own_status_and_rejection_list():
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
    test_w4_own_status_and_rejection_list()
