import { Component, lazy, Suspense, useState, useEffect, useCallback } from 'react'
import type { ReactNode } from 'react'
import { AppLayout } from '@/components/layout/AppLayout'
import { useResearchChat } from '@/hooks/useResearchChat'
import { useSourceTabs } from '@/hooks/useSourceTabs'
import { useStyleProfile, type RadarProfile } from '@/hooks/useStyleProfile'
import { usePreferences, type PreferencesData } from '@/hooks/usePreferences'
import type { AppMode, MainTab } from '@/types'
import { CARD_PROMPTS, type CardType } from '@/lib/cardPrompts'

const SettingsDialog = lazy(() => import('@/components/settings/SettingsDialog').then((m) => ({ default: m.SettingsDialog })))
const StyleQuizModal = lazy(() => import('@/components/style/StyleQuizModal').then((m) => ({ default: m.StyleQuizModal })))

export default function App() {
  const {
    history, conversations, selectedId, setSelectedId, messages, streaming, latestCardData,
    handleNewConversation, handleArchiveConversation, handleDeleteConversation,
    handleSendMessage, handleStopStream, handleResume
  } = useResearchChat()
  const { fetchProfile } = useStyleProfile()
  const { fetchPreferences } = usePreferences()
  const [mode, setMode] = useState<AppMode>('analysis')
  const [activeTab, setActiveTab] = useState<MainTab>('fundamental')
  const [symbol, setSymbol] = useState<string>('600519')
  // 右侧卡片开关（两模式统一，默认开启）
  const [panelOpen, setPanelOpen] = useState(true)
  // 待发送到右侧对话的预设提示词（卡片「AI 分析」触发）
  const [panelPrompt, setPanelPrompt] = useState<string | null>(null)
  // 投资画像（右侧栏模块 + 左下角气泡）
  const [profile, setProfile] = useState<RadarProfile | null>(null)
  const [profileLoading, setProfileLoading] = useState(true)
  const [preferences, setPreferences] = useState<PreferencesData | null>(null)
  const [quizOpen, setQuizOpen] = useState(false)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const { sourceTabs, activeSourceId, handleOpenSource, handleSelectSourceTab, handleCloseSourceTab } =
    useSourceTabs(setPanelOpen)

  // 快捷键：Cmd/Ctrl + 1/2 切换分析 / 操盘模式
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (!e.metaKey && !e.ctrlKey) return
      if (e.key === '1') {
        e.preventDefault()
        setMode('analysis')
      } else if (e.key === '2') {
        e.preventDefault()
        setMode('trading')
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  // 加载投资画像（右侧栏模块 + 气泡状态）
  useEffect(() => {
    let cancelled = false
    fetchProfile()
      .then((p) => {
        if (!cancelled) setProfile(p)
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setProfileLoading(false)
      })
    fetchPreferences()
      .then((d) => {
        if (!cancelled) setPreferences(d)
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [fetchProfile, fetchPreferences])

  // 问卷提交成功 → 刷新画像（右侧栏 + 气泡变已生成）
  const handleQuizCompleted = useCallback(() => {
    setQuizOpen(false)
    setProfileLoading(true)
    fetchProfile()
      .then((p) => {
        if (p) setProfile(p)
      })
      .catch(() => {})
      .finally(() => setProfileLoading(false))
    fetchPreferences()
      .then((d) => {
        if (d) setPreferences(d)
      })
      .catch(() => {})
  }, [fetchProfile, fetchPreferences])

  // 卡片「AI 分析」→ 打开右侧对话并发送预设提示词
  const handleAiAnalyze = useCallback(
    (cardType: CardType) => {
      const prompt = CARD_PROMPTS[cardType]?.(symbol) ?? ''
      if (!prompt) return
      setPanelOpen(true)
      setPanelPrompt(prompt)
    },
    [symbol],
  )

  // 右侧对话发送完成后清空待发提示词
  const handlePromptConsumed = useCallback(() => {
    setPanelPrompt(null)
  }, [])

  return (
    <ErrorBoundary>
      <AppLayout
        mode={mode}
        onModeChange={setMode}
        activeTab={activeTab}
        onTabChange={setActiveTab}
        symbol={symbol}
        onSymbolChange={setSymbol}
        panelOpen={panelOpen}
        onPanelToggle={() => setPanelOpen((v) => !v)}
        panelPrompt={panelPrompt}
        onPromptConsumed={handlePromptConsumed}
        onAiAnalyze={handleAiAnalyze}
        conversations={conversations}
        selectedConversationId={selectedId}
        onSelectConversation={(id) => setSelectedId(id)}
        onNewConversation={handleNewConversation}
        onArchiveConversation={handleArchiveConversation}
        onDeleteConversation={handleDeleteConversation}
        history={history}
        messages={messages}
        streaming={streaming}
        onSendMessage={handleSendMessage}
        onStopStream={handleStopStream}
        onResume={handleResume}
        latestCardData={latestCardData}
        profile={profile}
        profileLoading={profileLoading}
        onStartQuiz={() => { setProfile(null); setPreferences(null); setQuizOpen(true) }}
        onRetakeQuiz={() => { setProfile(null); setPreferences(null) }}
        preferences={preferences}
        sourceTabs={sourceTabs}
        activeSourceId={activeSourceId}
        onOpenSource={handleOpenSource}
        onSelectSourceTab={handleSelectSourceTab}
        onCloseSourceTab={handleCloseSourceTab}
        onOpenSettings={() => setSettingsOpen(true)}
      />
      {/* 冷启动问卷弹窗（30 题分页） */}
      <Suspense fallback={null}>
        {quizOpen && <StyleQuizModal open onClose={() => setQuizOpen(false)} onCompleted={handleQuizCompleted} />}
        {settingsOpen && <SettingsDialog open onClose={() => setSettingsOpen(false)} />}
      </Suspense>
    </ErrorBoundary>
  )
}

/** 渲染错误兜底：组件崩溃时展示错误信息而非白屏 */
class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state: { error: Error | null } = { error: null }

  static getDerivedStateFromError(error: Error) {
    return { error }
  }

  render() {
    if (this.state.error) {
      return (
        <div className="flex h-screen w-screen items-center justify-center bg-[var(--color-bg-base)]">
          <div className="max-w-md rounded-xl border border-[var(--color-border)] bg-white p-5">
            <p className="text-xl font-medium text-[var(--color-text-primary)]">页面渲染出错</p>
            <p className="mt-2 break-all text-base text-[var(--color-danger)]">{this.state.error.message}</p>
            <button
              onClick={() => this.setState({ error: null })}
              className="mt-4 rounded-md bg-[var(--color-accent)] px-3 py-1 text-xs text-white hover:bg-[var(--color-accent-hover)]"
            >
              重试
            </button>
          </div>
        </div>
      )
    }
    return this.props.children
  }
}
