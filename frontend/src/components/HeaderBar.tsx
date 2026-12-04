import { Settings2 } from 'lucide-react';
import { Button } from '@/components/ui/button';

/** 品牌相对整个窗口居中，设置按钮不参与标题定位。 */
export function HeaderBar({ onOpenSettings }: { onOpenSettings: () => void }) {
  return <header className="relative grid h-[52px] shrink-0 place-items-center border-b bg-background">
    <h1 className="font-serif text-[21px] font-medium tracking-tight">Pheme-Studio</h1>
    <Button className="absolute right-3 sm:right-5" variant="ghost" size="sm" onClick={onOpenSettings}><Settings2 />设置</Button>
  </header>;
}
