// Join only explicit file identities: similar timestamps or nicknames are not proof.
export function boardSessions(library: any, chats: any[], evidence: any[]) {
  const byPath = new Map(evidence.map(item => [item.path, item]));
  const rows: any[] = (library.anchors || []).flatMap((anchor: any) => (anchor.recording_sessions || []).map((session: any) => {
    const files = (session.files || []).map((file: any) => ({...file, archive_detail: byPath.get(file.path), upload_status: byPath.get(file.path)?.status || file.upload_status}));
    const primary = files.find((file: any) => file.path === session.merged_file?.path);
    const segments = files.filter((file: any) => file.path !== session.merged_file?.path);
    const durations = segments.map((file: any) => Number(file.integrity?.duration_seconds) || 0);
    const measured = Number(primary?.integrity?.duration_seconds);
    const duration = Number.isFinite(measured) && measured > 0 ? measured : (durations.length && durations.every((n: number) => Number.isFinite(n) && n > 0) ? durations.reduce((a: number,b: number)=>a+b,0) : null);
    return {...session, id:`media:${session.id}`, anchor:anchor.anchor, files, chats:[], duration,
      bytes:files.reduce((sum:number,file:any)=>sum+(Number(file.size)||0),0)};
  }));
  for (const chat of chats) {
    const matches = rows.filter(row => row.anchor === chat.anchor && chat.recording_file && row.files.some((file:any)=>file.name===chat.recording_file));
    if (matches.length === 1) matches[0].chats.push(chat);
    else rows.push({id:`chat:${chat.id}`, anchor:chat.anchor, started_at:chat.started_at, files:[], chats:[chat], duration:null, bytes:0});
  }
  return rows.sort((a,b)=>b.started_at-a.started_at);
}

export function filterBoard(rows:any[], start:string, end:string, anchor:string) {
  const from=start?new Date(`${start}T00:00:00`).getTime()/1000:-Infinity;
  const until=end?new Date(`${end}T00:00:00`):null;
  if(until)until.setDate(until.getDate()+1);
  const to=until?until.getTime()/1000:Infinity;
  return rows.filter(row=>(!anchor||row.anchor===anchor)&&row.started_at>=from&&row.started_at<to);
}

export function boardSummary(rows:any[]) {
  return {sessions:rows.length, recordings:rows.filter(row=>row.files.length).length,
    bytes:rows.reduce((n,row)=>n+row.bytes,0),
    duration:rows.reduce((n,row)=>n+(row.duration||0),0), unknownDuration:rows.filter(row=>row.files.length&&row.duration==null).length,
    chats:rows.reduce((n,row)=>n+row.chats.reduce((sum:number,chat:any)=>sum+chat.count,0),0),
    unknownChat:rows.filter(row=>!row.chats.length).length};
}

export function localDate(date=new Date()) {
  return `${date.getFullYear()}-${String(date.getMonth()+1).padStart(2,'0')}-${String(date.getDate()).padStart(2,'0')}`;
}
