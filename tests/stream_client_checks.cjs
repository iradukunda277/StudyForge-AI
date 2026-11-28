/* Node's native Fetch/Streams exercise the exact browser decoder without a server. */
const assert=require('node:assert/strict');
require('../studyforge/static/stream.js');
const encoder=new TextEncoder();
function response(raw,chunk=3){
  let offset=0;
  return new Response(new ReadableStream({pull(controller){
    if(offset===raw.length){controller.close();return;}
    controller.enqueue(raw.slice(offset,offset+chunk));offset=Math.min(raw.length,offset+chunk);
  }}),{headers:{'Content-Type':'text/event-stream'}});
}
(async()=>{
  const seen=[];
  const data=': heartbeat\r\n\r\nevent: delta\r\ndata: {"text":"é 👩🏽‍🎓"}\r\n\r\nevent: complete\r\ndata: {"message":\r\ndata: "saved"}\r\n\r\n';
  await StudyForgeStream.read(response(encoder.encode(data)),(kind,value)=>seen.push([kind,value]));
  assert.deepEqual(seen,[['delta',{text:'é 👩🏽‍🎓'}],['complete',{message:'saved'}]]);
  await assert.rejects(()=>StudyForgeStream.read(response(encoder.encode('event: delta\ndata: {"text":"partial"}\n\n')),()=>{}),/before the answer was confirmed/);
  await assert.rejects(()=>StudyForgeStream.read(response(new Uint8Array([0xff,0xfe])),()=>{}));
  await assert.rejects(()=>StudyForgeStream.read(response(encoder.encode('data: '+'x'.repeat(1048577))),()=>{}),/limit/);
  await assert.rejects(()=>StudyForgeStream.read(response(encoder.encode('event: error\ndata: {"message":"timeout"}\n\n')),()=>{throw new Error('timeout');}),/timeout/);
  console.log('Browser stream decoder: 5 contracts passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
