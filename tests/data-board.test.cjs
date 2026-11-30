const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const ts=require('typescript');
const scope={exports:{},Date,Map,Set};
vm.runInNewContext(ts.transpileModule(fs.readFileSync('desktop-ui/src/dataBoard.ts','utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS}}).outputText,scope);
const {boardSessions,filterBoard,boardSummary,localDate}=scope.exports;
const start=new Date('2026-11-30T10:00:00').getTime()/1000;
const media={anchors:[{anchor:'测试主播',recording_sessions:[{id:'s',started_at:start,merged_file:{path:'/full'},files:[{path:'/a',name:'a',size:10,integrity:{duration_seconds:60}},{path:'/b',name:'b',size:20,integrity:{duration_seconds:70}},{path:'/full',name:'full',size:30,integrity:{duration_seconds:130}}]}]}]};
test('merged and segments counted once for duration, all physical bytes counted',()=>{
 const rows=boardSessions(media,[],[{path:'/full',status:'success',remote_checked_at:123}]);
 assert.equal(rows[0].duration,130);assert.equal(rows[0].bytes,60);assert.equal(rows[0].files[2].archive_detail.remote_checked_at,123);
 assert.equal(boardSummary(rows).unknownChat,1);assert.equal(media.anchors[0].recording_sessions[0].files[2].archive_detail,undefined);
});
test('joins exact recording identity only, retains chat-only and deleted media sessions',()=>{
 const rows=boardSessions(media,[{id:'c',anchor:'测试主播',recording_file:'a',started_at:start,count:5},{id:'d',anchor:'测试主播',recording_file:'deleted',started_at:start,count:2}],[]);
 assert.equal(rows.length,2);assert.equal(boardSummary(rows).chats,7);assert.equal(boardSummary(rows).recordings,1);
});
test('missing integrity never uses estimated group duration as measured duration',()=>{
 const rows=boardSessions({anchors:[{anchor:'A',recording_sessions:[{id:'s',started_at:start,duration_seconds:900,files:[{name:'a',size:1}]}]}]},[],[]);
 assert.equal(rows[0].duration,null);assert.equal(boardSummary(rows).unknownDuration,1);
});
test('calendar bounds include full end date, exclude next midnight, filter anchors',()=>{
 const rows=[{anchor:'A',started_at:new Date('2026-11-30T23:59:59').getTime()/1000},{anchor:'A',started_at:new Date('2026-12-01T00:00:00').getTime()/1000},{anchor:'B',started_at:start}];
 assert.equal(filterBoard(rows,'2026-11-30','2026-11-30','A').length,1);assert.equal(filterBoard(rows,'','','').length,3);
 assert.equal(localDate(new Date('2026-11-30T00:00:01')),'2026-11-30');
});
test('ambiguous same filenames never attach chat to arbitrary session',()=>{
 const duplicate=JSON.parse(JSON.stringify(media));duplicate.anchors[0].recording_sessions.push({...duplicate.anchors[0].recording_sessions[0],id:'other'});
 const rows=boardSessions(duplicate,[{id:'c',anchor:'测试主播',recording_file:'a',started_at:start,count:5}],[]);
 assert.equal(rows.length,3);assert.equal(rows.filter(row=>row.files.length&&row.chats.length).length,0);
});
