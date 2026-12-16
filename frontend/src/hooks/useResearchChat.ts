import { useConversationHistory, latestAssistant } from '@/hooks/useConversationHistory'
import { useState, useEffect, useMemo, useCallback, useRef } from 'react'
import type { ChatMessage, Conversation, Decision, DecisionCardData, StreamDisplay } from '@/types'
import { useChatApi } from '@/hooks/useChatApi'
import { useConversationStream } from '@/hooks/useChatStream'
import { conversationStreamStore } from '@/lib/conversationStreamStore'

export function useResearchChat() {
  const { createConversation, listConversations, archiveConversation, deleteConversation } = useChatApi()
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const { messages, setMessages, selectedIdRef, justCreated, reconcile, history } = useConversationHistory(selectedId)
  const assistantSequence = useRef(0)
  /** 当前会话的流式展示状态（存于组件外的会话级仓库，切换会话/卸载不中止流） */
  const streamState = useConversationStream(selectedId)
  // 初始加载会话列表（仅主控台 analysis 会话，右侧对话 panel 独立管理）
  useEffect(() => {
    listConversations({ kind: 'analysis' })
      .then(setConversations)
      .catch(() => {})
  }, [listConversations])

  // 从消息中提取最近一条 composite_decision 的 card_data（附带消息时间戳供目标价卡标注预测节点）
  const latestCardData = useMemo<DecisionCardData | null>(() => {
    for (let i = messages.length - 1; i >= 0; i--) {
      const m = messages[i]
      if (m.content_type === 'composite_decision' && m.card_data) {
        const card = m.card_data as DecisionCardData
        return { ...card, _analyzed_at: card._analyzed_at ?? m.createdAt }
      }
    }
    return null
  }, [messages])

  // 流式展示状态（当前会话有内容 / 生成中 / HITL 中断时非 null）
  const streaming = useMemo<StreamDisplay | null>(() => {
    const s = streamState
    if (
      !s.isStreaming &&
      !s.text &&
      !s.thinkingText &&
      s.subagentCards.length === 0 &&
      !s.isInterrupted &&
      !s.todos?.length &&
      !s.isResuming &&
      !s.outcome
    ) {
      return null
    }
    return s
  }, [streamState])

  const handleNewConversation = () => {
    // 「新建对话」= 回到欢迎页（不创建会话）；欢迎页实际发消息时才自动建会话
    // 不中止其它会话的流：任务在后台继续，切回该会话仍可见流式输出
    setMessages([])
    setSelectedId(null)
  }

  /** 刷新主控台会话列表（发送/归档/删除后标题与排序同步） */
  const refreshConversations = useCallback(async () => {
    try {
      const list = await listConversations({ kind: 'analysis' })
      setConversations(list)
    } catch {
      // 刷新失败保留现有列表
    }
  }, [listConversations])

  const handleArchiveConversation = async (id: string) => {
    try {
      await archiveConversation(id)
      if (selectedIdRef.current === id) {
        setSelectedId(null)
        setMessages([])
      }
      await refreshConversations()
    } catch {
      // silent
    }
  }

  const handleDeleteConversation = async (id: string) => {
    // 会话被删除：彻底丢弃该会话的流（中止 + 清空展示状态）
    conversationStreamStore.discard(id)
    try {
      await deleteConversation(id)
      if (selectedIdRef.current === id) {
        setSelectedId(null)
        setMessages([])
      }
      await refreshConversations()
    } catch {
      // silent
    }
  }

  /**
   * 停止生成：硬中断当前会话的流（已产出内容保留），随后延迟对账。
   *
   * 也是「软取消等待期间再次点击」的出口：不再等安全检查点，立即 abort。
   * 若用户此前已发来新消息，旧流收尾后该消息仍会自动发出。
   */
  const handleStopStream = useCallback(() => {
    const convId = selectedIdRef.current
    if (!convId) return
    conversationStreamStore.cancel(convId)
    void reconcile(convId, assistantSequence.current)
  }, [reconcile, selectedIdRef])

  const handleSendMessage = async (content: string) => {
    // 无会话时自动新建（欢迎页直接输入的场景）
    let convId = selectedId
    if (!convId) {
      try {
        const conv = await createConversation()
        setConversations((prev) => [conv, ...prev])
        justCreated.current = conv.id
        setSelectedId(conv.id)
        convId = conv.id
      } catch {
        return
      }
    }
    // 对账基准：本地已落库的 assistant 最大序号（用于判断本轮是否落库成功）
    const baseline = latestAssistant(messages)
    assistantSequence.current = baseline
    // 乐观插入用户消息（临时 id，流结束后刷新为真实消息）
    const tempUserMsg: ChatMessage = {
      id: `tmp-${Date.now()}`,
      conversationId: convId,
      role: 'user',
      content,
      sequence: 0,
      createdAt: new Date().toISOString(),
    }
    setMessages((prev) => [...prev, tempUserMsg])

    // 发起请求：该会话已有流在进行时走「软取消 + 自动重发」（旧流在安全检查点
    // 主动退出，避免打断执行到一半的工具调用），否则直接发起新一轮。
    // 被中断的旧轮内容以带「用户手动中断」标记的消息交接回来，须插在本条用户消息
    // 之前，否则「一问一答」的时间顺序会颠倒。
    // 若以 HITL 中断结束则保留确认卡片，不清空该会话的流式状态
    const interrupted = await conversationStreamStore.interrupt(convId, content, {
      onRoundInterrupted: (message) =>
        setMessages((prev) => {
          const idx = prev.findIndex((m) => m.id === tempUserMsg.id)
          if (idx < 0) return prev
          return [...prev.slice(0, idx), message, ...prev.slice(idx)]
        }),
    })
    if (interrupted) return

    await reconcile(convId, baseline)
    // 首条消息后标题/时间戳更新，同步会话列表
    await refreshConversations()
  }

  // HITL resume：提交用户决策并续流；续流结束后刷为后端落库消息
  const handleResume = async (decisions: Decision[]) => {
    const convId = selectedIdRef.current
    if (!convId) return
    const baseline = latestAssistant(messages)
    assistantSequence.current = baseline
    const stillInterrupted = await conversationStreamStore.resume(convId, decisions)
    if (stillInterrupted) return

    await reconcile(convId, baseline)
    await refreshConversations()
  }

  return {
    history, conversations, selectedId, setSelectedId, messages, streaming, latestCardData,
    handleNewConversation, handleArchiveConversation, handleDeleteConversation,
    handleSendMessage, handleStopStream, handleResume
  }
}
