import type { HistoryControl } from '@/hooks/useConversationHistory'
import type { AppMode, ChatMessage, Citation, Decision, MainTab, StreamDisplay } from '@/types'
import type { CardType } from '@/lib/cardPrompts'
import { Bot } from 'lucide-react'
import { ChatView } from '@/components/chat/ChatView'
import { lazy, Suspense } from 'react'
import { cn } from '@/lib/utils'

interface MainAreaProps {
  mode: AppMode
  activeTab: MainTab
  onTabChange: (tab: MainTab) => void
  symbol: string
  onSymbolChange: (symbol: string) => void
  /** 操盘模式右侧 AI 对话栏开关（关闭时导航栏 AI 图标为恢复入口） */
  panelOpen: boolean
  onPanelToggle: () => void
  conversationTitle: string | null
  /** 当前会话 id（流式等待提示条据此读取时序元信息） */
  conversationId: string | null
  history: HistoryControl
  messages: ChatMessage[]
  streaming: StreamDisplay | null
  onSendMessage: (content: string) => void
  /** 停止生成：中止当前会话的流（已产出内容保留） */
  onStopStream?: () => void
  /** HITL 中断后提交用户决策（resume 续流） */
  onResume: (decisions: Decision[]) => void
  /** 卡片「AI 分析」→ 右侧对话发起预设提问 */
  onAiAnalyze: (type: CardType) => void
  /** 点击信息来源 → 右侧新建内嵌 tab（仅分析模式生效） */
  onOpenSource: (citation: Citation) => void
}

const ResearchBoard = lazy(() => import('@/components/research/ResearchBoard'))
const tabs: { key: MainTab; label: string }[] = [
  { key: 'fundamental', label: '财务与估值' },
  { key: 'technical', label: '行情走势' },
]

export function MainArea({
  mode,
  activeTab,
  onTabChange,
  symbol,
  onSymbolChange,
  panelOpen,
  onPanelToggle,
  conversationTitle,
  conversationId,
  history,
  messages,
  streaming,
  onSendMessage,
  onStopStream,
  onResume,
  onAiAnalyze,
  onOpenSource,
}: MainAreaProps) {
  // 分析模式（主控台）：中间直接是 AI 对话板，无 Tab 导航
  if (mode === 'analysis') {
    return (
      <main className="flex flex-1 min-w-0">
        <ChatView
          conversationTitle={conversationTitle}
          conversationId={conversationId}
          history={history}
          messages={messages}
          streaming={streaming}
          onSendMessage={onSendMessage}
          onStop={onStopStream}
          onResume={onResume}
          panelOpen={panelOpen}
          onPanelToggle={onPanelToggle}
          onOpenSource={onOpenSource}
        />
      </main>
    )
  }


  return (
    <main className="flex flex-1 min-w-0">
      <div className="flex flex-1 min-w-0 flex-col">
        {/* 数据导航 + 右侧 AI 对话入口 */}
        <nav className="flex h-11 shrink-0 items-end gap-1 border-b border-[var(--color-border)] bg-[var(--color-bg-surface)] px-3">
          <div className="flex min-w-0 flex-1 items-end gap-1">
            {tabs.map((tab) => (
              <button
                key={tab.key}
                onClick={() => onTabChange(tab.key)}
                className={cn(
                  'relative h-full px-4 text-base transition-colors',
                  activeTab === tab.key
                    ? 'font-medium text-[var(--color-accent)]'
                    : 'text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]',
                )}
              >
                {tab.label}
                {activeTab === tab.key && (
                  <span className="absolute inset-x-2 bottom-0 h-0.5 rounded-full bg-[var(--color-accent)]" />
                )}
              </button>
            ))}
          </div>

          {/* 靠右：AI 对话栏开关（关闭后作为恢复入口） */}
          <button
            onClick={onPanelToggle}
            className={cn(
              'mb-1 flex h-7 items-center gap-1.5 rounded-full px-3 text-xs font-medium transition-all',
              panelOpen
                ? 'bg-[var(--color-accent)] text-white'
                : 'bg-[var(--color-accent-soft)] text-[var(--color-accent)] hover:bg-[var(--color-accent)] hover:text-white',
            )}
            title={panelOpen ? '关闭 AI 对话栏' : '打开 AI 对话栏'}
          >
            <Bot className="h-3.5 w-3.5" />
            AI 对话
          </button>
        </nav>

        <Suspense fallback={<p className="p-6 text-sm">正在加载数据面板…</p>}>
          <ResearchBoard {...{ activeTab, symbol, onSymbolChange, onAiAnalyze }} />
        </Suspense>
      </div>
    </main>
  )
}
