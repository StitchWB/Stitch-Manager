import { useRef, useEffect, useState, useCallback } from 'react';
import { ArrowDown, MessageSquare } from 'lucide-react';
import { ChatMessage } from './ChatMessage';


import { t } from '@/lib/i18n';
import type { ChatMessage as ChatMessageType } from '../../stores/chat';
import { EmptyState, LoadingSpinner } from '@/components/ui';
import { ButtonBase } from '@/components/ui/ButtonBase';

interface ChatHistoryProps {
  messages: ChatMessageType[];
  isLoading?: boolean;
  onCopyMessage?: (id: string) => void;
  onEditMessage?: (id: string) => void;
  onRegenerateMessage?: (id: string) => void;
  onDeleteMessage?: (id: string) => void;
}

/**
 * Scrollable chat message history component.
 * Auto-scrolls to bottom when new messages arrive.
 */
export function ChatHistory({
  messages,
  isLoading,
  onCopyMessage,
  onEditMessage,
  onRegenerateMessage,
  onDeleteMessage,
}: ChatHistoryProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const [autoScroll, setAutoScroll] = useState(true);
  const [showScrollBtn, setShowScrollBtn] = useState(false);

  // Auto-scroll only while the user is parked at the bottom — otherwise a
  // streaming reply would yank the view away from what they're reading.
  useEffect(() => {
    if (autoScroll && bottomRef.current) {
      bottomRef.current.scrollIntoView({ behavior: 'smooth' });
    }
  }, [messages, autoScroll]);

  const handleScroll = useCallback(() => {
    const el = containerRef.current;
    if (!el) return;
    const isAtBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 100;
    setAutoScroll(isAtBottom);
    setShowScrollBtn(!isAtBottom && messages.length > 5);
  }, [messages.length]);

  const scrollToBottom = () => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
    setAutoScroll(true);
  };

  if (messages.length === 0) {
    return (
      <div className="flex-1 flex flex-col items-center justify-center p-8">
        <EmptyState 
          icon={MessageSquare} 
          title={t('chat.emptyTitle')}
          description={t('chat.emptyDescription')}
        />
        <div className="mt-6 flex flex-wrap gap-2 justify-center">
          {[t('chat.suggestionExplainCode'), t('chat.suggestionHelpDebug'), t('chat.suggestionWriteFunction')].map((suggestion) => (
            <span
              key={suggestion}
              className="px-3 py-1.5 text-xs bg-vsc-input border border-vsc-border 
                         rounded-full text-vsc-text-muted"
            >
              {suggestion}
            </span>
          ))}
        </div>
      </div>
    );
  }

  return (
    <div className="relative flex-1 min-h-0 flex flex-col">
    <div
      ref={containerRef}
      onScroll={handleScroll}
      className="flex-1 overflow-y-auto"
    >
      <div className="max-w-4xl mx-auto">
        {messages.map((message) => (
          <ChatMessage
            key={message.id}
            message={message}
            onCopy={onCopyMessage}
            onEdit={onEditMessage}
            onRegenerate={onRegenerateMessage}
            onDelete={onDeleteMessage}
          />
        ))}
        
        {/* Typing indicator when loading and last message is not streaming */}
        {isLoading && messages.length > 0 && !messages[messages.length - 1]?.isStreaming && (
          <div className="flex gap-3 p-4 bg-white/[0.02]">
            <div className="w-8 h-8 rounded-lg flex items-center justify-center shrink-0 bg-vsc-green/20 text-vsc-green">
              <LoadingSpinner size="sm" color="primary" />
            </div>
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2 mb-1">
                <span className="text-xs font-medium text-vsc-green">
                  {t('chat.assistant')}
                </span>
              </div>
            </div>
          </div>
        )}
        <div ref={bottomRef} />
      </div>
    </div>
    {showScrollBtn && (
      <ButtonBase
        onClick={scrollToBottom}
        className="absolute bottom-3 right-3 p-2 rounded-full text-slate-300 hover:text-white transition-colors bg-vsc-panel-solid border border-white/15 shadow-lg"
        aria-label={t('common.scrollToBottom')}
      >
        <ArrowDown className="w-4 h-4" />
      </ButtonBase>
    )}
    </div>
  );
}
