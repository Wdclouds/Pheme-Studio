import { BookOpen, PanelLeftClose, PanelLeftOpen, Plus, Trash2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import type { HistoryRecord } from '@/hooks/useStudioHistory';
import { SCENARIO_LABELS } from '@/types/studio';

interface Props {
  collapsed:boolean; onToggle:()=>void; entries:HistoryRecord[]; selected:string|null; busy:boolean;
  onNew:()=>void; onOpen:(entry:HistoryRecord)=>void; onDelete:(id:string)=>void; onLexicon:()=>void;
}
const date = new Intl.DateTimeFormat('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});
/** 小屏保留窄轨，展开时覆盖工作台而不挤压正文。 */
export function HistorySidebar({collapsed,onToggle,entries,selected,busy,onNew,onOpen,onDelete,onLexicon}:Props) {
  const toggle = collapsed ? '展开历史记录' : '收起历史记录';
  return <aside aria-label="历史记录" className={'history-side flex min-h-0 shrink-0 flex-col overflow-hidden border-r bg-secondary transition-[width] duration-200 '+(collapsed?'w-12':'w-60 max-md:absolute max-md:inset-y-0 max-md:left-0 max-md:z-30 max-md:shadow-lg')}>
    <div className={'flex items-center py-3 '+(collapsed?'justify-center':'justify-between px-4')}>
      {!collapsed && <h2 className="text-sm font-semibold">历史记录</h2>}
      <Button size="icon" variant="ghost" title={toggle} aria-label={toggle} aria-expanded={!collapsed} onClick={onToggle}>{collapsed?<PanelLeftOpen/>:<PanelLeftClose/>}</Button>
    </div>
    <Button disabled={busy} title="新建选题" aria-label="新建选题" variant={collapsed?'ghost':'outline'} size={collapsed?'icon':'sm'} className={collapsed?'self-center':'mx-3 justify-start'} onClick={onNew}><Plus/>{!collapsed && '新建选题'}</Button>
    <nav aria-label="本机历史会话" className="min-h-0 flex-1 overflow-y-auto px-2 pt-4">
      {!collapsed && (entries.length ? entries.map(row=><div key={row.id} className={'group mb-1 flex items-center rounded-md hover:bg-muted '+(row.id===selected?'bg-muted':'')}>
        <button type="button" disabled={busy} aria-current={row.id===selected?'page':undefined} className="min-w-0 flex-1 px-2 py-2.5 text-left disabled:opacity-50" onClick={()=>onOpen(row)}>
          <span className="block truncate text-sm font-medium" title={row.title}>{row.title}</span>
          <span className="mt-1 block text-[11px] text-muted-foreground">{date.format(row.createdAt)} · 第 {row.rounds} 轮 · {row.finalScore == null?'待审':`${row.finalScore} 分`}</span>
          {/* 场景与附件数一并显示：同一选题用不同场景写过，光看标题分不出来 */}
          <span className="mt-0.5 flex items-center gap-1.5 text-[10px] text-muted-foreground">
            <span className="rounded border border-border bg-[var(--agent-bg)] px-1 leading-4">{SCENARIO_LABELS[row.options.scenario] ?? '定题深挖'}</span>
            {(row.options.attachmentNames?.length ?? 0) > 0 && <span>📎 {row.options.attachmentNames.length} 份文档</span>}
          </span>
        </button>
        <Button size="icon" variant="ghost" disabled={busy} title="删除记录" aria-label={'删除记录：'+row.title} onClick={()=>onDelete(row.id)}><Trash2/></Button>
      </div>) : <p className="px-2 text-xs leading-6 text-muted-foreground">还没有历史稿件。<br/>产出第一稿后，会话会自动保存在这里。</p>)}
    </nav>
    <div className="flex shrink-0 border-t p-1.5">
      <Button variant="ghost" aria-label="合规词库" title="合规词库" className={collapsed?'mx-auto':'w-full justify-start'} size={collapsed?'icon':'sm'} onClick={onLexicon}><BookOpen/>{!collapsed && '合规词库'}</Button>
    </div>
  </aside>;
}
