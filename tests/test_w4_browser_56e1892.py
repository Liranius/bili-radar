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
  const v=await put(page,k)
  const csv=await save('导出 CSV')
  console.log('draft',k,'first write',JSON.stringify(w),'draft kept',visible===draft,'second write',JSON.stringify(v),'external note still in CSV',csv.includes(saved))
  check(visible===draft,id,'Draft lost at poll, row '+k)
  check(csv.includes(saved)&&!csv.includes(draft),id,'Stale draft overwrote peer, row '+k)
 }
 await peer.close()
 await page.reload({waitUntil:'networkidle'})
 for(const f of back.keys())fs.unlinkSync(f)
 await stage('生成任务书','任务书已生成')
 for(const [k,v] of back)fs.writeFileSync(k,v)
 let target
 if(i===0){
  target=path.join(dir,env.REVIEW_TARGET + '.json')
  const x=JSON.parse(back.get(target).toString('utf8'))
  for(const v of x.highlights)v.quote='这是一段绝不会出现的文字'
  fs.writeFileSync(target,JSON.stringify(x))
 }else{target=[...back.keys()][0];fs.writeFileSync(target,'{}')}
 await page.getByText('可收集',{exact:true}).waitFor()
 if(i===0){
  execFileSync(env.REVIEW_PYTHON,['-B','-m','bili_radar','analyze','--collect','--run-dir',id,'--runs-dir',env.REVIEW_RUNS,'--quiet'], {cwd:path.resolve('..'),encoding:'utf8',timeout:45000})
  await page.reload({waitUntil:'networkidle'})
  await ready()
  const cliText=await summary()
  const cliStage=JSON.parse(fs.readFileSync(path.join(env.REVIEW_RUNS,id,'manifest.json'),'utf8')).stages.analyze_collect
  console.log('CLI processed',cliStage.accepted,cliStage.insufficient,cliStage.failed_claims,await state(),cliText)
  if(cliStage.insufficient!==1 || cliStage.failed_claims!==2 || cliStage.accepted!==9) throw Error('CLI fixture changed')
  check(/素材不足\s*1/.test(cliText) && /引文失败\s*2/.test(cliText),id,'Wrong CLI counts on Web')
  await screen('cli')
 }
 const [resp]=await Promise.all([page.waitForResponse(r=>r.url().endsWith('/agent/collect')),stage('收集校验','收集校验完成')])
 const sum=(await resp.json()).summary
 await page.reload({waitUntil:'networkidle'})
 await ready()
 const reason=page.locator('.card').filter({hasText:'拒绝记录'})
 console.log('processed',sum.accepted,sum.insufficient,sum.failed_claims,sum.rejected,await state(),await summary())
 if(i===0){
  if(!(sum.insufficient===1 && sum.failed_claims===2))throw Error('insufficient not triggered')
 }else{
  if(sum.rejected!==1)throw Error('rejection not triggered')
  await reason.getByText('查看拒收 JSON').first().click()
  const info=JSON.parse(await reason.locator('pre').first().innerText())
  console.log('rejection detail',info.bvid,info.issues.length)
 }
 await screen('before')
 for(const f of back.keys())fs.unlinkSync(f)
 await stage('生成任务书','任务书已生成')
 await page.reload({waitUntil:'networkidle'});await ready()
 const text=await summary()
 console.log('new jobs',await state(),text,'old rejection cards',await reason.count())
 await screen('after')
 check(!/拒绝\s*[1-9]|素材不足\s*[1-9]|引文失败\s*[1-9]/.test(text) && await reason.count()===0,id,'Previous rejection or insufficiency shown in new batch')
 await ctx.close()
}
}finally{await browser.close()}
if(issues.length)throw Error(issues.join('\n'))"""

def test_w4_drafts_and_new_batch():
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
            env=dict(os.environ,REVIEW_TARGET=archive_field("m4Video9"),WEB_BASE='http://127.0.0.1:'+str(ss.getsockname()[1]),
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
    test_w4_drafts_and_new_batch()
