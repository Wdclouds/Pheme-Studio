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
    const session = snapshot.sessionStart;
    // 会话开始负载只带 scenario 与附件名；briefContext 与 attachmentIds 只在
    // 用户的 options 里有（历史记录另存），所以两边分开取值。
    const {topic,platform,tone} = session ?? options;
    const scenario = session?.scenario ?? options.scenario;
    const attachmentNames = session?.attachment_names ?? options.attachmentNames;
    // 历史只用 topic/platform/tone 等会话信息，模型配置不进入另一份本地存储。
    // 会话负载本身要留着：策划阶段详情靠它显示「这场是国际时事、挂了两份文档」。
    // 所以只把 settings 清空（那里才有 base_url / model / key 摘要），其余原样落盘。
    const safeStart = session
      ? {...session, settings: {...session.settings, llm_api_key: '', llm_base_url: '', llm_model: '', image_api_key: '', image_api_url: '', image_api_model: ''}}
      : null;
    latest.current = {id:snapshot.sessionId,title:topic,createdAt:Date.now(),rounds:lastDraft?.round ?? 0,
      finalScore:snapshot.done?.final_score ?? snapshot.audits.at(-1)?.score ?? null,
      options:{topic,platform,tone,maxReviewRounds:options.maxReviewRounds,scenario,
        briefContext:options.briefContext,
        attachmentIds:options.attachmentIds,
        attachmentNames},approved,
      snapshot:{...snapshot,sessionStart:safeStart,running:false,needsLlmKey:false}};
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
