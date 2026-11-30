const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const ts=require('typescript');
const scope={exports:{},require:name=>{
  if(name==='react/jsx-runtime')return {jsx:(type,props)=>({type,props}),jsxs:(type,props)=>({type,props})};
  if(name==='./anchorStatus')return {anchorStatus:(_anchor,state)=>state.presence};
  if(name==='lucide-react')return {Video:'Video',Headphones:'Headphones',Radio:'Radio'};
  throw new Error(name);
}};
vm.runInNewContext(ts.transpileModule(fs.readFileSync('desktop-ui/src/AnchorSessionActions.tsx','utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX}}).outputText,scope);
const render=props=>scope.exports.AnchorSessionActions({anchor:{id:'a',name:'A'},state:{presence:{live:true,recording:false,label:'正在直播'}},audio:{status:'idle',anchorId:''},listenerId:'',pending:false,onAudio:()=>{},onChat:()=>{},...props}).props.children;
test('live does not imply recording, audio, or chat; render never starts playback',()=>{
  let calls=0;
  const children=render({onAudio:()=>calls++});
  assert.equal(calls,0);
  assert.equal(children[0].props.children,'直播中');
  assert.equal(children[1].props.children[1],'未录制');
  assert.equal(children[2].props['aria-pressed'],false);
  assert.equal(children[3].props['aria-pressed'],false);
  children[2].props.onClick();assert.equal(calls,1);
});
test('audio and chat identities independent; existing sessions can stop while offline',()=>{
  const children=render({state:{presence:{live:false,recording:false,label:'待确认'}},audio:{status:'playing',anchorId:'a'},listenerId:'a'});
  assert.equal(children[2].props.disabled,false);
  assert.equal(children[3].props.disabled,false);
  assert.equal(children[2].props['aria-label'],'停止声音 A');
  const other=render({audio:{status:'playing',anchorId:'b'},listenerId:'a'});
  assert.equal(other[2].props['aria-pressed'],false);
  assert.equal(other[3].props['aria-pressed'],true);
});
test('unknown/offline or pending blocks new sessions',()=>{
  for(const props of [{state:{presence:{live:false,recording:false,label:'未开播'}}},{pending:true},{disconnected:true}]){
    const children=render(props);assert.equal(children[2].props.disabled,true);assert.equal(children[3].props.disabled,true);
  }
});
