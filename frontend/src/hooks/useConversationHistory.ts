import { useCallback, useEffect, useRef, useState } from 'react'
import type { ChatMessage } from '@/types'
import { useChatApi } from './useChatApi'
import { conversationStreamStore, STREAM_RECONCILE_DELAY_MS } from '@/lib/conversationStreamStore'

export function latestAssistant(messages: ChatMessage[]) {
  return messages.reduce((max, m) => m.role === 'assistant' ? Math.max(max, m.sequence) : max, 0)
}

export function useConversationHistory(selectedId: string | null) {
  const { getMessages } = useChatApi()
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [before, setBefore] = useState<number | null>(null)
  const [loading, setLoading] = useState(false)
  const [failed, setFailed] = useState(false)
  const selectedIdRef = useRef<string | null>(null)
  const justCreated = useRef<string | null>(null)
  const generation = useRef(0)

  const load = useCallback(async (id: string, cursor?: number) => {
    const request = ++generation.current
    setLoading(true)
    setFailed(false)
    try {
      const page = await getMessages(id, cursor)
      if (request !== generation.current || selectedIdRef.current !== id) return
      setBefore(page.before)
      setMessages(prev => cursor ? [...page.items, ...prev] :
        [...page.items, ...prev.filter(m => m.id.startsWith('tmp-') &&
          !page.items.some(saved => saved.role === m.role && saved.content === m.content))])
    } catch {
      if (request === generation.current) setFailed(true)
    } finally {
      if (request === generation.current) setLoading(false)
    }
  }, [getMessages])

  useEffect(() => {
    generation.current++
    selectedIdRef.current = selectedId
    setBefore(null)
    setFailed(false)
    setLoading(false)
    if (selectedId && justCreated.current === selectedId) {
      justCreated.current = null
    } else {
      setMessages([])
      if (selectedId) void load(selectedId)
    }
    return () => {
      selectedIdRef.current = null
    }
  }, [selectedId, load])

  const reconcile = useCallback(async (id: string, baseline: number) => {
    await new Promise(resolve => setTimeout(resolve, STREAM_RECONCILE_DELAY_MS))
    const page = await getMessages(id).catch(() => null)
    if (!page || conversationStreamStore.hasActiveStream(id)) return
    if (selectedIdRef.current === id) {
      // Keep older pages already opened. A fresh window supersedes pending history requests.
      generation.current++
      setLoading(false)
      setFailed(false)
      const first = page.items[0]?.sequence
      setMessages(prev => {
        if (!first) return prev
        const older = prev.filter(m => m.sequence > 0 && m.sequence < first && !m.id.startsWith('tmp-'))
        return [...older, ...page.items]
      })
      setBefore(prev => first && prev && prev < first ? prev : page.before)
    }
    if (conversationStreamStore.getSnapshot(id).outcome !== 'failed' && latestAssistant(page.items) > baseline) {
      conversationStreamStore.clear(id)
    }
  }, [getMessages])

  const history = {
    label: loading ? '加载中…' : failed ? '加载失败，点击重试' : before ? '加载更早的消息' : '',
    load: () => { if (selectedId && !loading) void load(selectedId, before ?? undefined) },
  }
  return { messages, setMessages, selectedIdRef, justCreated, reconcile, history }
}

export type HistoryControl = ReturnType<typeof useConversationHistory>['history']
