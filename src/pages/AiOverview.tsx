import type { LucideIcon } from 'lucide-react';
import {
  Activity,
  ArrowRight,
  BookOpen,
  Cable,
  KeyRound,
  LayoutDashboard,
  MessageSquare,
  Orbit,
  Route,
  Server,
  Waypoints,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';

import Header from '@/components/layout/Header';
import { Button, ButtonBase, GlassCard, PageHeader } from '@/components/ui';
import { useAppStore } from '@/stores/app';
import { t } from '@/lib/i18n';
import { cn } from '@/lib/utils';

interface HubAction {
  title: string;
  description: string;
  to: string;
  icon: LucideIcon;
  tone: string;
  secondaryTo?: string;
  secondaryLabel?: string;
}

interface HubGroup {
  title: string;
  description: string;
  actions: HubAction[];
}

export default function AiOverview() {
  const navigate = useNavigate();
  // Subscribing to language keeps t() output in sync on locale switch.
  useAppStore(state => state.language);

  const groups: HubGroup[] = [
    {
      title: t('ai.overviewPage.g1Title'),
      description: t('ai.overviewPage.g1Desc'),
      actions: [
        {
          title: t('ai.overviewPage.accountsTitle'),
          description: t('ai.overviewPage.accountsDesc'),
          to: '/ai/providers',
          icon: Server,
          tone: 'text-sky-300 bg-sky-500/10',
        },
        {
          title: t('ai.overviewPage.keysTitle'),
          description: t('ai.overviewPage.keysDesc'),
          to: '/ai/providers',
          icon: KeyRound,
          tone: 'text-violet-300 bg-violet-500/10',
        },
        {
          title: 'Antigravity',
          description: t('ai.overviewPage.antigravityDesc'),
          to: '/ai/antigravity',
          icon: Orbit,
          tone: 'text-amber-300 bg-amber-500/10',
        },
      ],
    },
    {
      title: t('ai.overviewPage.g2Title'),
      description: t('ai.overviewPage.g2Desc'),
      actions: [
        {
          title: t('ai.overviewPage.routingTitle'),
          description: t('ai.overviewPage.routingDesc'),
          to: '/ai/routing',
          icon: Route,
          tone: 'text-emerald-300 bg-emerald-500/10',
        },
        {
          title: t('ai.overviewPage.integrationsTitle'),
          description: t('ai.overviewPage.integrationsDesc'),
          to: '/ai/integrations',
          icon: Cable,
          tone: 'text-cyan-300 bg-cyan-500/10',
        },
        {
          title: t('ai.overviewPage.monitoringTitle'),
          description: t('ai.overviewPage.monitoringDesc'),
          to: '/ai/monitor',
          icon: Activity,
          tone: 'text-rose-300 bg-rose-500/10',
        },
      ],
    },
    {
      title: t('ai.overviewPage.g3Title'),
      description: t('ai.overviewPage.g3Desc'),
      actions: [
        {
          title: t('ai.overviewPage.chatTitle'),
          description: t('ai.overviewPage.chatDesc'),
          to: '/ai/chat',
          icon: MessageSquare,
          tone: 'text-indigo-300 bg-indigo-500/10',
        },
        {
          title: t('modelSync.overviewCardTitle'),
          description: t('modelSync.overviewCardDescription'),
          to: '/ai/model-sync',
          icon: Waypoints,
          tone: 'text-fuchsia-300 bg-fuchsia-500/10',
          secondaryTo: '/ai/opencode-config',
          secondaryLabel: t('modelSync.overviewAdvancedLink'),
        },
        {
          title: 'NotebookLM',
          description: t('ai.overviewPage.notebooklmDesc'),
          to: '/ai/notebooklm',
          icon: BookOpen,
          tone: 'text-teal-300 bg-teal-500/10',
        },
      ],
    },
  ];

  return (
    <div className="flex h-full flex-col overflow-hidden bg-void-base">
      <Header title="AI Hub" icon={<LayoutDashboard size={18} />} />
      <PageHeader
        eyebrow="AI Hub"
        title={t('ai.overviewPage.pageTitle')}
        description={t('ai.overviewPage.pageDesc')}
        actions={
          <Button variant="primary" size="sm" onClick={() => navigate('/ai/providers')}>
            {t('ai.overviewPage.openProviders')}
          </Button>
        }
      />

      <div className="flex-1 overflow-y-auto p-4 md:p-6">
        <div className="w-full max-w-[1600px] space-y-6">
          {groups.map(group => (
            <section key={group.title}>
              <div className="mb-3">
                <h2 className="text-sm font-semibold text-white">{group.title}</h2>
                <p className="mt-1 text-xs text-slate-500">{group.description}</p>
              </div>
              <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
                {group.actions.map(action => {
                  const Icon = action.icon;
                  return (
                    <GlassCard key={action.title} className="group p-4 transition-colors hover:border-white/15">
                      <div className="flex items-start gap-3">
                        <div className={cn('flex h-9 w-9 shrink-0 items-center justify-center rounded-lg', action.tone)}>
                          <Icon size={16} />
                        </div>
                        <div className="min-w-0 flex-1">
                          <h3 className="text-sm font-medium text-slate-100">{action.title}</h3>
                          <p className="mt-1 text-xs leading-5 text-slate-500">{action.description}</p>
                          {action.secondaryTo && action.secondaryLabel ? (
                            <ButtonBase
                              type="button"
                              onClick={() => navigate(action.secondaryTo as string)}
                              className="mt-2 text-[11px] text-indigo-300 transition-colors hover:text-indigo-200"
                            >
                              {action.secondaryLabel}
                            </ButtonBase>
                          ) : null}
                        </div>
                        <Button
                          variant="ghost"
                          size="xs"
                          onClick={() => navigate(action.to)}
                          aria-label={action.title}
                        >
                          <ArrowRight size={14} />
                        </Button>
                      </div>
                    </GlassCard>
                  );
                })}
              </div>
            </section>
          ))}
        </div>
      </div>
    </div>
  );
}
