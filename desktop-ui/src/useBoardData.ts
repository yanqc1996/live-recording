import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from './api';

export function useBoardData() {
  const [data,setData]=useState<any>();
  const [error,setError]=useState('');
  const [loading,setLoading]=useState(true);
  const busy=useRef(false);
  const mounted=useRef(false);
  const load=useCallback(async()=>{
    if(busy.current)return;
    busy.current=true;
    if(mounted.current)setLoading(true);
    try {
      const [media,chat]=await Promise.all([api<any>('/api/media-library'),api<any>('/api/chat-archives')]);
      if(mounted.current){setData({library:media.library||{},evidence:media.upload_reconciliation?.files||[],chats:chat.sessions||[],chatBytes:chat.total_bytes||0,updatedAt:Date.now()});setError('');}
    }catch(reason){if(mounted.current)setError((reason as Error).message);}
    finally{busy.current=false;if(mounted.current)setLoading(false);}
  },[]);
  useEffect(()=>{mounted.current=true;void load();const timer=setInterval(()=>{if(!document.hidden)void load();},30000);return()=>{mounted.current=false;clearInterval(timer);};},[load]);
  return {data,error,loading,load};
}
