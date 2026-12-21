import {
  User,
  Settings2,
  Wifi,
  Volume2,
  LayoutGrid,
  MonitorSmartphone,
} from 'lucide-react';
import { TabButton } from '@/components/ui';
import { t } from '@/lib/i18n';
import { useAppStore } from '@/stores/app';

export type ConfigTab = 'all' | 'identity' | 'browser' | 'network' | 'launch' | 'notify';

interface ConfigTabsProps {
  activeTab: ConfigTab;
  onTabChange: (tab: ConfigTab) => void;
  disabled?: boolean;
}

const tabDefs: { id: ConfigTab; labelKey: string; icon: React.ReactNode }[] = [
  { id: 'all', labelKey: 'autoReg.configTabs.all', icon: <LayoutGrid className="w-3.5 h-3.5" /> },
  { id: 'identity', labelKey: 'autoReg.configTabs.identity', icon: <User className="w-3.5 h-3.5" /> },
  { id: 'browser', labelKey: 'autoReg.configTabs.browser', icon: <MonitorSmartphone className="w-3.5 h-3.5" /> },
  { id: 'network', labelKey: 'autoReg.configTabs.network', icon: <Wifi className="w-3.5 h-3.5" /> },
  { id: 'launch', labelKey: 'autoReg.configTabs.launch', icon: <Settings2 className="w-3.5 h-3.5" /> },
  { id: 'notify', labelKey: 'autoReg.configTabs.notify', icon: <Volume2 className="w-3.5 h-3.5" /> },
];

export function ConfigTabs({ activeTab, onTabChange, disabled }: ConfigTabsProps) {
  // Subscribing to language keeps t() output in sync on locale switch.
  useAppStore(state => state.language);
  const tabs = tabDefs.map(tab => ({ ...tab, label: t(tab.labelKey) }));
  return (
    <div className="shrink-0 px-3 pb-2">
      <div className="flex gap-1 p-1 rounded-xl bg-white/[0.02] border border-white/5 shadow-inner shadow-black/20">
        {tabs.map(tab => (
          <TabButton
            key={tab.id}
            active={activeTab === tab.id}
            onClick={() => onTabChange(tab.id)}
            icon={tab.icon}
            label={tab.label}
            disabled={disabled}
            title={disabled ? t('autoReg.configTabs.disabledWhileRunning') : tab.label}
            className="flex-1 !px-0.5 !py-1.5 !gap-1 text-2xs font-bold tracking-tight"
          />
        ))}
      </div>
      {disabled && (
        <p className="px-1 pt-1 text-[10px] text-slate-600">
          {t('autoReg.configTabs.disabledWhileRunning')}
        </p>
      )}
    </div>
  );
}
