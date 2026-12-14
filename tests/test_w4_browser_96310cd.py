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
import path from 'node:path'
const env=process.env, browser=await chromium.launch({executablePath:env.CHROME_PATH,headless:true})
const issues=[]
const check=(ok,id,msg)=>{if(!ok) issues.push(id+' '+msg)}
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
 const label=async()=>await row.locator('..').locator('.pill').allInnerTexts()
 await button('查看').click()
 await page.locator('details summary').click()
 console.log('job opens', (await page.locator('details pre').innerText()).length>20)
 await row.fill('旧备注')
 console.log('initial',await update('保存备注'),await update('采用'),'labels',await label())
 await row.fill('')
 console.log('explicit clear',await update('保存备注'),(await save('导出 CSV')).includes('旧备注'))
 await page.reload({waitUntil:'networkidle'});await ready()
 console.log('cleared after reload',await row.inputValue()==='')
 await row.fill('旧备注')
 await update('保存备注')
 for (const k of back.keys()) fs.unlinkSync(k)
 await stage('生成任务书','任务书已生成')
 console.log('new batch',await state(),await summary())
 check(!/通过\s*10\s*份/.test(await summary()),id,'Previous batch still shown as accepted')
 await screen('no-returns')
 const other=await page.context().newPage()
 await other.goto(page.url(),{waitUntil:'networkidle'})
 await other.getByPlaceholder('选题备注').first().fill('另一个窗口保存的新备注')
 const [res]=await Promise.all([other.waitForResponse(r=>r.request().method()==='PUT'),other.getByRole('button',{name:'保存备注',exact:true}).first().click()])
 console.log('second editor PUT',res.status(),(await res.json()).record)
 await other.close()
 const [refresh]=await Promise.all([page.waitForResponse(r=>r.url().endsWith('/agent')&&r.request().method()==='GET')])
 await refresh.finished()
 await page.waitForTimeout(480)
 await ready()
 console.log('poll latest revision',Object.values((await refresh.json()).curation).map(v=>[v.note,v.revision]),'visible',await row.inputValue())
 if(await button('保存备注').isEnabled()){
 const [over]=await Promise.all([page.waitForResponse(r=>r.request().method()==='PUT'),button('保存备注').click()])
 await page.waitForTimeout(550);await ready()
 console.log('save without editing',over.status(),over.request().headers()['if-match'],(await over.json()).record?.note,'csv kept latest?',(await save('导出 CSV')).includes('另一个窗口保存的新备注'))
 }
 check((await save('导出 CSV')).includes('另一个窗口保存的新备注'),id,'Stale note overwrote the other window')
 for(const [k,v] of back)fs.writeFileSync(k,v)
 let first=[...back.keys()][0]
 if(i===0){
  first=path.join(dir,env.REVIEW_TARGET + '.json')
  const x=JSON.parse(back.get(first).toString('utf8'))
  for(const v of x.highlights)v.quote='这是一段绝不会出现的文字'
  fs.writeFileSync(first,JSON.stringify(x))
 }else{fs.writeFileSync(first,'{}')}
 await page.getByText('可收集',{exact:true}).waitFor()
 const [resp]=await Promise.all([page.waitForResponse(r=>r.url().endsWith('/agent/collect')),stage('收集校验','收集校验完成')])
 const sum=(await resp.json()).summary
 console.log('collect',sum.accepted,sum.insufficient,sum.failed_claims,sum.rejected)
 await page.reload({waitUntil:'networkidle'});await ready()
 const reason=page.locator('.card').filter({hasText:'拒绝记录'})
 console.log('reload',await state(),await summary(),'has insufficiency?',/材[料素]不足|素材不足/.test(await page.locator('body').innerText()),'rejection links',await reason.locator('a,button,details').count(),'error',await err())
 if(i===0){
   check(sum.insufficient===1 && sum.failed_claims===2 && sum.accepted===9,id,'Fixture was not exercised')
   check(/材料不足|素材不足|证据不足/.test(await page.locator('body').innerText()),id,'Missing insufficient material after reload')
 }else{
   check(sum.rejected===1,id,'Expected one rejection')
   check((await reason.locator('a,button,details,[role=button]').count())>0,id,'No rejection detail control')
 }
 await screen('outcome')
 fs.writeFileSync(first,back.get(first))
 await stage('收集校验','收集校验完成')
 console.log('retry',await state(),await summary())
 await page.close()
}
} finally {await browser.close()}
if(issues.length) throw Error(issues.join('\n'))"""

def test_w4_batch_summary_and_two_windows():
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
                     REVIEW_RUNS=str(root/'runs'),REVIEW_NAMES=json.dumps(refs),
                     CHROME_PATH=os.environ.get('CHROME_PATH',str(chrome)),SHOTS_DIR=str(root))
            cp=subprocess.run(['node','--input-type=module','-'],cwd=origin/'frontend',input=code,
                              env=env,encoding='utf8',errors='replace',capture_output=True,timeout=150)
            print(cp.stdout)
            assert cp.returncode==0, cp.stderr[-1500:]
        finally:
            server.should_exit=True
            th.join(timeout=4)
            app.state.tasks.shutdown()

if __name__=='__main__':
    test_w4_batch_summary_and_two_windows()
