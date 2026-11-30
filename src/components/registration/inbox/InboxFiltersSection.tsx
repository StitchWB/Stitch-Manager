import { t } from '@/lib/i18n';
import { Tooltip } from '@/components/ui/Tooltip';
import { Input, Button, Checkbox, FormGrid } from '@/components/ui';
import { Filter, Search } from 'lucide-react';
import { CollapsibleSection } from '@/components/ui';
import { cn } from '@/lib/utils';

export interface InboxFiltersSectionProps {
  queryFrom: string;
  onQueryFromChange: (value: string) => void;
  querySubject: string;
  onQuerySubjectChange: (value: string) => void;
  queryBody: string;
  onQueryBodyChange: (value: string) => void;
  unreadOnly: boolean;
  onUnreadOnlyChange: (value: boolean) => void;
  session: unknown;
  isBusy: boolean;
  disabled?: boolean;
  onList: () => void;
  allExpanded: boolean;
}

export function InboxFiltersSection({
  queryFrom,
  onQueryFromChange,
  querySubject,
  onQuerySubjectChange,
  queryBody,
  onQueryBodyChange,
  unreadOnly,
  onUnreadOnlyChange,
  session,
  isBusy,
  disabled,
  onList,
  allExpanded,
}: InboxFiltersSectionProps) {
  return (
    <CollapsibleSection
      title={t('autoReg.inboxFiltersSection.sectionTitle')}
      description={t('autoReg.inboxFiltersSection.sectionDescription')}
      icon={<Filter className="w-5 h-5 text-slate-400" />}
      defaultExpanded={allExpanded || false}
      disabled={disabled || !session}
      className="p-3"
    >
      <div className={cn('space-y-3', !session && 'opacity-60')}>
        <FormGrid responsive>
          <Tooltip content={t('autoReg.inboxFiltersSection.fromTooltip')}>
            <Input
              label={t('autoReg.inboxFiltersSection.fromLabel')}
              value={queryFrom}
              onChange={e => onQueryFromChange(e.target.value)}
              placeholder={t('autoReg.inboxFiltersSection.fromPlaceholder')}
              disabled={!session || disabled || isBusy}
            />
          </Tooltip>
          <Tooltip content={t('autoReg.inboxFiltersSection.subjectTooltip')}>
            <Input
              label={t('autoReg.inboxFiltersSection.subjectLabel')}
              value={querySubject}
              onChange={e => onQuerySubjectChange(e.target.value)}
              placeholder={t('autoReg.inboxFiltersSection.subjectPlaceholder')}
              disabled={!session || disabled || isBusy}
            />
          </Tooltip>
          <Tooltip content={t('autoReg.inboxFiltersSection.bodyTooltip')}>
            <Input
              label={t('autoReg.inboxFiltersSection.bodyLabel')}
              value={queryBody}
              onChange={e => onQueryBodyChange(e.target.value)}
              placeholder={t('autoReg.inboxFiltersSection.bodyPlaceholder')}
              disabled={!session || disabled || isBusy}
            />
          </Tooltip>
          <div className="flex items-end">
            <Tooltip content={t('autoReg.inboxFiltersSection.unreadTooltip')}>
              <Checkbox
                checked={unreadOnly}
                onChange={e => onUnreadOnlyChange(e.target.checked)}
                disabled={!session || disabled || isBusy}
                label={t('autoReg.inboxFiltersSection.unreadLabel')}
              />
            </Tooltip>
          </div>
        </FormGrid>

        <div className="flex gap-2 flex-wrap">
          <Tooltip content={t('autoReg.inboxFiltersSection.listTooltip')}>
            <Button
              variant="primary"
              size="sm"
              onClick={onList}
              disabled={!session || disabled || isBusy}
            >
              <Search className="w-4 h-4" /> {t('autoReg.inboxFiltersSection.listButton')}
            </Button>
          </Tooltip>
        </div>
      </div>
    </CollapsibleSection>
  );
}
