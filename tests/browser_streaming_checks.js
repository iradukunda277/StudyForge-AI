/* Run through playwright-cli run-code with the isolated browser fixture installed.
   Existing authenticated page must contain a completed long answer. */
async (page) => {
  const viewport=page.viewportSize(),width=viewport.width,label=width===1440?'desktop':width===820?'tablet':'mobile';
  await page.reload();
  await page.locator('.message').first().waitFor();
  await page.evaluate(()=>{
    window.__streamQA={};window.__longTasks=[];
    new PerformanceObserver(list=>window.__longTasks.push(...list.getEntries().map(e=>e.duration))).observe({type:'longtask',buffered:false});
  });
  const count=await page.locator('.message').count();
  await page.getByRole('textbox',{name:'Message StudyForge'}).fill('A long guide for browser verification');
  await page.getByRole('button',{name:'Send message',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('.stream-draft .markdown')?.textContent.length>650);
  const first=await page.locator('.stream-draft .markdown').innerText();
  await page.waitForFunction(n=>document.querySelector('.stream-draft .markdown')?.textContent.length>n+500,first.length);
  await page.setViewportSize({width:width+1,height:viewport.height+60});
  await page.setViewportSize(viewport);
  await page.waitForFunction(()=>{const e=document.getElementById('messages');return e.scrollHeight-e.clientHeight-e.scrollTop<10;});
  const bottom=await page.locator('#messages').evaluate(e=>e.scrollHeight-e.clientHeight-e.scrollTop);
  if(bottom>10)throw new Error(label+': failed automatic follow: '+bottom);
  await page.locator('#messages').evaluate(e=>{e.scrollTop-=650;e.dispatchEvent(new Event('scroll'));});
  // Exercise the passive wheel path too. Touch gestures are checked in a touch context.
  await page.locator('#messages').dispatchEvent('wheel',{deltaY:-20});
  if(label==='mobile'){
    await page.locator('#messages').evaluate(e=>{
      e.dispatchEvent(new TouchEvent('touchstart',{touches:[new Touch({identifier:1,target:e,clientX:150,clientY:200})]}));
      e.dispatchEvent(new TouchEvent('touchmove',{touches:[new Touch({identifier:1,target:e,clientX:150,clientY:300})]}));
    });
  }
  const top=await page.locator('#messages').evaluate(e=>e.scrollTop);
  const length=await page.locator('.stream-draft .markdown').evaluate(e=>e.textContent.length);
  await page.waitForFunction(n=>document.querySelector('.stream-draft .markdown')?.textContent.length>n+550,length);
  const after=await page.locator('#messages').evaluate(e=>e.scrollTop);
  if(Math.abs(after-top)>2)throw new Error(label+': forced reader scroll: '+top+' -> '+after);
  if(!await page.getByRole('button',{name:'Jump to latest'}).isVisible())throw new Error('Missing Jump to latest');
  await page.screenshot({path:'output/playwright/'+label+'-reading.png',scale:'css'});
  await page.getByRole('button',{name:'Jump to latest'}).focus();
  await page.keyboard.press('Enter');
  await page.waitForFunction(()=>{const e=document.getElementById('messages');return e.scrollHeight-e.clientHeight-e.scrollTop<10;});
  await page.screenshot({path:'output/playwright/'+label+'-streaming.png',scale:'css'});
  await page.getByRole('button',{name:'Stop generating',exact:true}).focus();
  await page.keyboard.press('Enter');
  await page.waitForFunction(()=>document.getElementById('composerStatus').textContent.startsWith('Generation stopped'));
  if(await page.locator('.message').count()!==count)throw new Error('Partial message persisted');
  const longTasks=await page.evaluate(()=>window.__longTasks);
  await page.reload();
  await page.locator('.message').first().waitFor();
  if(await page.locator('.message').count()!==count)throw new Error('Reload duplicated messages');
  const overflow=await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth);
  if(overflow)throw new Error(label+': horizontal viewport overflow');
  await page.evaluate(({label,top,after,count,bottom,longTasks})=>{window.__streamQA={label,top,after,count,bottom,longTasks,follow:true,readerPositionPreserved:true,stop:true,reload:true,keyboard:true};},{label,top,after,count,bottom,longTasks});
}
