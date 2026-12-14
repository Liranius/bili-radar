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
 const page=await browser.newPage({viewport:{width:1440,height:1050}})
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
 for (const k of back.keys()) fs.unlinkSync(k)
 await stage('生成任务书','任务书已生成')
 console.log('dialogs',dialogs,'empty',await state())
 let first=[...back.keys()][0]
 for(const [k,v] of back)fs.writeFileSync(k,k===first?'{}':v)
 await page.getByText('可收集',{exact:true}).waitFor()
 await stage('收集校验','收集校验完成')
 const reason=page.locator('.card').filter({hasText:'拒绝记录'})
 check((await reason.count())===1,id,'Missing rejection')
 console.log('bad',await state(),await reason.count(),'links',await reason.locator('a').count(),'error',await err())
 await screen('reject')
 fs.writeFileSync(first,back.get(first))
 await stage('收集校验','收集校验完成')
 check(await reason.count()===0 && await state()==='已收集',id,'Retry did not clear the rejection')
 console.log('restored',await state(),await reason.count())
 await stage('生成报告','报告已生成')
 const jsonl=await save('analysis.jsonl')
 check(jsonl.trim().split('\n').length===10,id,'Expected ten JSONL records')
 console.log('jsonl',jsonl.trim().split('\n').map(x=>JSON.parse(x)).length)
 const text='复审保留, "测试"'
 await row.fill(text)
 console.log('saved',await update('保存备注'),'status only',await update('暂存'))
 await page.reload({waitUntil:'networkidle'});await ready()
 const csv=await save('导出 CSV')
 console.log('reload',JSON.stringify(await row.inputValue()),'error',await err(),'csv',csv.includes('复审保留'))
 await screen('reload')
 check((await err()).length===0,id,'Visible page error: '+(await err()).join(','))
 check(csv.includes('复审保留'),id,'Note lost on status-only PUT')
 check(await row.inputValue()===text,id,'Note not restored on reload')
 await update('保存备注')
 check((await save('导出 CSV')).includes('复审保留'),id,'Unedited note lost when saving')
 await page.close()
}
} finally {await browser.close()}
if (issues.length) throw Error(issues.join('\n'))"""

def test_w4_browser_round_trip():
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
    test_w4_browser_round_trip()
