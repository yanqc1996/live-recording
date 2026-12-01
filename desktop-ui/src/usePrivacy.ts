import { useEffect, useState } from 'react';
const KEY='liveRecorderPrivacy';
const EVENT='live-recorder-privacy';
export function usePrivacy() {
  const [privacy,setPrivacyState]=useState(()=>localStorage.getItem(KEY)==='1');
  useEffect(()=>{void window.liveRecorderDesktop?.setPrivacyDisplay?.(privacy).catch(()=>{});},[privacy]);
  useEffect(()=>{
    const sync=()=>setPrivacyState(localStorage.getItem(KEY)==='1');
    window.addEventListener('storage',sync);window.addEventListener(EVENT,sync);
    return()=>{window.removeEventListener('storage',sync);window.removeEventListener(EVENT,sync);};
  },[]);
  const setPrivacy=(enabled:boolean)=>{localStorage.setItem(KEY,enabled?'1':'0');setPrivacyState(enabled);window.dispatchEvent(new Event(EVENT));};
  return {privacy,setPrivacy};
}
