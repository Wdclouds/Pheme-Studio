import { useEffect, useState } from 'react';
import { CommandIsland } from '@/components/CommandIsland';
import { HeaderBar } from '@/components/HeaderBar';
import { HistorySidebar } from '@/components/HistorySidebar';
import { LexiconDrawer } from '@/components/LexiconDrawer';
import { OutputWorkspace } from '@/components/OutputWorkspace';
import { PipelineRibbon } from '@/components/PipelineRibbon';
import { SettingsModal } from '@/components/SettingsModal';
import { TooltipProvider } from '@/components/ui/tooltip';
import { useStudioHistory, type HistoryRecord } from '@/hooks/useStudioHistory';
import { useStudioStream } from '@/hooks/useStudioStream';
import { loadSettings, saveSettings } from '@/lib/settings';
import type { RunOptions, StudioSettings } from '@/types/studio';

const defaults: RunOptions = {topic:'',platform:'微信公众号 + 抖音短视频',tone:'权威深度兼顾通俗',maxReviewRounds:2};
const narrow = '(max-width: 767px)';

/** 同一份会话状态驱动进程链、工作台和历史，避免编辑、导出与重写读到不同稿件。 */
export default function App() {
  const [settings,setSettings] = useState(loadSettings);
  const [settingsOpen,setSettingsOpen] = useState(false);
  const [lexiconOpen,setLexiconOpen] = useState(false);
  const [collapsed,setCollapsed] = useState(()=>matchMedia(narrow).matches);
  const [options,setOptions] = useState(defaults);
  const [approved,setApproved] = useState(false);
  const [inputEpoch,setInputEpoch] = useState(0);
  const stream = useStudioStream(settings);
  const history = useStudioHistory(stream.snapshot,options,approved);
  const openSettings = () => setSettingsOpen(true);
  useEffect(()=>{if(stream.needsLlmKey) setSettingsOpen(true)},[stream.needsLlmKey]);
  useEffect(()=>{
    const query=matchMedia(narrow); const changed=()=>setCollapsed(query.matches);
    query.addEventListener('change',changed);return ()=>query.removeEventListener('change',changed);
  },[]);
  function changeSettings(patch:Partial<StudioSettings>) {
    const next = {...settings,...patch}; setSettings(next); saveSettings(next);
  }
  function newTopic() {
    history.flush(); stream.reset(); setOptions({...defaults}); setApproved(false);setInputEpoch(i=>i+1);
    if(matchMedia(narrow).matches) setCollapsed(true);
  }
  function openHistory(entry:HistoryRecord) {
    history.flush(); setOptions(entry.options); setApproved(entry.approved); stream.restore(entry.snapshot);
    setInputEpoch(i=>i+1); if(matchMedia(narrow).matches) setCollapsed(true);
  }
  function send(feedback?:string) {
    if(stream.running) return false;
    if(!settings.llm_api_key.trim()){openSettings();return false}
    if(feedback===undefined && options.topic.trim().length<2) return false;
    history.flush();setApproved(false);
    if(feedback!==undefined) void stream.revise({...options,editorFeedback:feedback});
    else void stream.start({...options,topic:options.topic.trim()});
    return true;
  }
  return <TooltipProvider delayDuration={150}>
    <div className="flex h-dvh min-h-0 flex-col overflow-hidden bg-background text-foreground">
      <HeaderBar onOpenSettings={openSettings}/>
      <div className="relative flex min-h-0 flex-1">
        <HistorySidebar collapsed={collapsed} onToggle={()=>setCollapsed(c=>!c)} entries={history.entries} selected={stream.sessionId} busy={stream.running} onNew={newTopic} onOpen={openHistory} onDelete={id=>{if(id===stream.sessionId)newTopic();history.remove(id)}} onLexicon={()=>setLexiconOpen(true)}/>
        {!collapsed && <button type="button" className="absolute inset-0 z-20 bg-foreground/10 md:hidden" aria-label="关闭历史记录侧栏" onClick={()=>setCollapsed(true)}/>}
        <main className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
          <PipelineRibbon state={stream.snapshot}/>
          {(stream.error || history.warning) && <p role="alert" className="shrink-0 border-b bg-[var(--alert-bg)] px-4 py-2 text-xs text-destructive">{[stream.error?.message,stream.error?.hint,history.warning].filter(Boolean).join(' · ')}</p>}
          <OutputWorkspace key={stream.sessionId??'empty'} state={stream.snapshot} settings={settings} approved={approved} onApprove={()=>setApproved(true)} onOpenSettings={openSettings} onEditDraft={(round,patch)=>{setApproved(false);stream.editDraft(round,patch)}} onAudio={(id,round,url,voice)=>{stream.updateAudio(id,round,url,voice);if(stream.sessionId===id && stream.drafts.at(-1)?.round===round)setApproved(false)}}/>
          <CommandIsland key={inputEpoch} options={options} onChange={patch=>setOptions(prev=>({...prev,...patch}))} running={stream.running} hasDraft={stream.drafts.length>0} onStart={()=>send()} onRevise={send} onStop={stream.stop} onNew={newTopic}/>
        </main>
      </div>
      <SettingsModal open={settingsOpen} settings={settings} onOpenChange={setSettingsOpen} onChange={changeSettings}/>
      <LexiconDrawer open={lexiconOpen} onOpenChange={setLexiconOpen} baseUrl={settings.apiBaseUrl}/>
    </div>
  </TooltipProvider>;
}
