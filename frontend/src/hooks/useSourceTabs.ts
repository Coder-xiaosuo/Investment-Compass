import { useState } from 'react'
import type { Citation, SourceTab } from '@/types'

export function useSourceTabs(openPanel: (open: boolean) => void) {
  const [state, setState] = useState<{ tabs: SourceTab[]; active: string | null }>({ tabs: [], active: null })

  function handleOpenSource(citation: Citation) {
    const url = citation.url
    if (!url || !/^https?:\/\//i.test(url)) return
    openPanel(true)
    setState(({ tabs }) => ({
      tabs: tabs.some((t) => t.id === url)
        ? tabs
        : [...tabs, { id: url, url, title: citation.title || url, source: citation.source }],
      active: url,
    }))
  }

  function handleCloseSourceTab(id: string) {
    setState((prev) => {
      const tabs = prev.tabs.filter((tab) => tab.id !== id)
      return { tabs, active: prev.active === id ? tabs.at(-1)?.id ?? null : prev.active }
    })
  }

  return {
    sourceTabs: state.tabs,
    activeSourceId: state.active,
    handleOpenSource,
    handleSelectSourceTab: (active: string) => setState((prev) => ({ ...prev, active })),
    handleCloseSourceTab,
  }
}
