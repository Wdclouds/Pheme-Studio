import { useCallback, useEffect, useRef, useState } from 'react';
import type { StreamState } from './useStudioStream';
import type { RunOptions } from '@/types/studio';

const KEY = 'pheme.studio.history.v1';
export interface HistoryRecord {
  id: string; title: string; createdAt: number; rounds: number; finalScore: number | null;
  options: RunOptions; approved: boolean; snapshot: StreamState;
}

/** 浏览器存储不包含 BYOK 设置。格式异常时不改写原有记录。 */
function readHistory(): HistoryRecord[] {
  const records: unknown = JSON.parse(localStorage.getItem(KEY) ?? '[]');
  if (!Array.isArray(records) || records.some(r => !r?.id || !r.options || !Array.isArray(r.snapshot?.drafts) || !Array.isArray(r.snapshot.feed) || !Array.isArray(r.snapshot.audits) || !r.snapshot.topology)) throw new Error('历史记录格式无法读取');
  return records;
}

/** 保存首稿、审校和结束状态；流式文本分批落盘，切走或刷新时刷入最后一批。 */
export function useStudioHistory(snapshot: StreamState, options: RunOptions, approved: boolean) {
  const [entries,setEntries] = useState<HistoryRecord[]>(() => { try {return readHistory()} catch {return []} });
  const [warning,setWarning] = useState('');
  const latest = useRef<HistoryRecord | null>(null);
  const commit = useCallback((change:(old:HistoryRecord[])=>HistoryRecord[]) => {
    try {
      const next = change(readHistory());
      localStorage.setItem(KEY, JSON.stringify(next)); setEntries(next); setWarning('');
    } catch { setWarning('历史记录未保存。请检查浏览器存储空间，当前稿件仍可导出。'); }
  }, []);
  const flush = useCallback(() => {
    const entry = latest.current;
    if (!entry) return;
    commit(old => {
      const index = old.findIndex(row => row.id === entry.id);
      if (index < 0) return [entry,...old];
      return old.map((row,i) => i === index ? {...entry,createdAt:row.createdAt} : row);
    });
    latest.current = null;
  }, [commit]);
  const lastDraft = snapshot.drafts.at(-1);
  useEffect(() => {
    if (!snapshot.sessionId || (!lastDraft && (!snapshot.done || snapshot.done.status === 'failed'))) return;
    const {topic,platform,tone} = snapshot.sessionStart ?? options;
    // 历史只用 topic/platform/tone 等会话信息，模型配置不进入另一份本地存储。
    latest.current = {id:snapshot.sessionId,title:topic,createdAt:Date.now(),rounds:lastDraft?.round ?? 0,
      finalScore:snapshot.done?.final_score ?? snapshot.audits.at(-1)?.score ?? null,
      options:{topic,platform,tone,maxReviewRounds:options.maxReviewRounds},approved,
      snapshot:{...snapshot,sessionStart:null,running:false,needsLlmKey:false}};
  }, [snapshot,lastDraft,options.maxReviewRounds,approved]);
  useEffect(() => {flush()}, [snapshot.drafts,snapshot.audits,snapshot.assets,snapshot.done,snapshot.running,approved,flush]);
  useEffect(() => {
    const sync = () => {try {setEntries(readHistory())} catch {setWarning('无法读取浏览器中的历史记录。')}};
    const changed = (e:StorageEvent) => {if(e.key === KEY || e.key === null) sync()};
    sync(); const timer = window.setInterval(flush,1200);
    window.addEventListener('pagehide',flush); window.addEventListener('storage',changed);
    return () => {clearInterval(timer);window.removeEventListener('pagehide',flush);window.removeEventListener('storage',changed);flush()};
  }, [flush]);
  const remove = (id:string) => { if(latest.current?.id === id) latest.current=null; commit(old => old.filter(e=>e.id!==id)) };
  return {entries,warning,flush,remove};
}
