import { createApi } from '@/lib/http'
import type { Conversation, ChatMessage } from '@/types'

/** Python 后端通用响应包装 */
interface ApiResponse<T> {
  code: number
  message: string
  data: T
}

function mapConversation(raw: any): Conversation {
  return {
    id: String(raw.id),
    title: raw.title || '',
    createdAt: raw.created_at || '',
    updatedAt: raw.updated_at || '',
    tokenCount: raw.token_count,
    contextTokens: raw.context_tokens,
  }
}

function mapMessage(raw: any): ChatMessage {
  let cardData: Record<string, any> | undefined
  if (raw.card_data) {
    if (typeof raw.card_data === 'string') {
      try { cardData = JSON.parse(raw.card_data) } catch { cardData = undefined }
    } else {
      cardData = raw.card_data
    }
  }
  return {
    id: String(raw.id),
    conversationId: String(raw.conversation_id),
    role: raw.role || 'user',
    content: raw.content || '',
    content_type: raw.content_type || undefined,
    sequence: raw.sequence || 0,
    tokenCount: raw.token_count,
    card_data: cardData,
    createdAt: raw.created_at || '',
  }
}

const api = createApi(30000)

api.interceptors.response.use((response) => {
  if (response.data.code !== 0) throw new Error(response.data.message || '会话操作失败')
  return response
})

function createChatApi() {
  const createConversation = async (title?: string, kind?: string): Promise<Conversation> => {
    const res = await api.post<ApiResponse<any>>('/chat/conversation', { title, kind: kind || 'analysis' })
    return mapConversation(res.data.data)
  }

  const listConversations = async (params?: { status?: string; kind?: string }): Promise<Conversation[]> => {
    const res = await api.get<ApiResponse<any[]>>('/chat/conversation/list', { params })
    return (res.data.data || []).map(mapConversation)
  }

  const renameConversation = async (id: string, title: string): Promise<void> => {
    await api.put<ApiResponse<any>>(`/chat/conversation/${id}/title`, { title })
  }

  const archiveConversation = async (id: string): Promise<void> => {
    await api.put(`/chat/conversation/${id}/archive`)
  }

  const deleteConversation = async (id: string): Promise<void> => {
    await api.delete(`/chat/conversation/${id}`)
  }

  const getMessages = async (id: string, before?: number) => {
    const res = await api.get<ApiResponse<{ items: any[]; next_before?: number }>>(
      `/chat/conversation/${id}/message`,
      { params: { before, pageSize: 50 } },
    )
    const data = res.data.data
    return { items: data.items.map(mapMessage), before: data.next_before ?? null }
  }

  return {
    createConversation,
    listConversations,
    renameConversation,
    archiveConversation,
    deleteConversation,
    getMessages,
  }
}

const chatApi = createChatApi()

export function useChatApi() {
  return chatApi
}
