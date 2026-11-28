/* Incremental fetch/SSE reader. No dependency on HTTP chunk boundaries. */
(() => {
  'use strict';
  async function read(response, onEvent) {
    if(!response.body || !response.headers.get('content-type')?.includes('text/event-stream'))throw new Error('The server did not return a chat stream.');
    const reader=response.body.getReader(),decoder=new TextDecoder('utf-8',{fatal:true});
    let parts=[],lineSize=0,lines=[],size=0,complete=false,skipLF=false;
    function line(){
      const value=parts.join('');parts=[];lineSize=0;
      if(!value){
        let kind='message';const data=[];
        for(const entry of lines){if(entry.startsWith('event:'))kind=entry.slice(6).trim();else if(entry.startsWith('data:'))data.push(entry.slice(5).replace(/^ /,''));}
        lines=[];size=0;
        if(data.length){const value=JSON.parse(data.join('\n'));onEvent(kind,value);if(kind==='complete')complete=true;}
      }else if(!value.startsWith(':')){lines.push(value);size+=value.length;}
    }
    function feed(text){
      if(!text)return;
      if(skipLF){if(text.startsWith('\n'))text=text.slice(1);skipLF=false;}
      if(!text)return;
      const pieces=text.split(/(\r\n|\r|\n)/);
      for(let i=0;i<pieces.length;i++){
        if(i%2){line();if(complete)return;}
        else{parts.push(pieces[i]);lineSize+=pieces[i].length;}
        if(size+lineSize>1048576)throw new Error('Chat stream frame exceeds its limit.');
      }
      skipLF=text.endsWith('\r');
    }
    try{
      while(!complete){const {value,done}=await reader.read();feed(decoder.decode(value,{stream:!done}),done);if(done)break;}
      if(!complete)throw new Error('The connection ended before the answer was confirmed. Retry to check whether it was saved.');
    }finally{await reader.cancel().catch(()=>{});reader.releaseLock();}
  }
  globalThis.StudyForgeStream={read};
})();
