import { useEffect, useState } from 'react'
import { useFundamentalApi, type DataQuality, type ReportVersion } from '@/hooks/useFundamentalApi'

const sources: Record<string, string> = {
  akshare_em_report: '东方财富',
  akshare_sina_report: '新浪财经',
  cninfo_original: '巨潮原始公告',
  tushare_fina_indicator: 'Tushare',
}

function Versions({ symbol, period }: { symbol: string; period: string }) {
  const { fetchVersions } = useFundamentalApi()
  const [items, setItems] = useState<ReportVersion[] | null>()
  useEffect(() => {
    let active = true
    fetchVersions(symbol, period).catch(() => null).then(data => { if (active) setItems(data) })
    return () => { active = false }
  }, [symbol, period, fetchVersions])

  if (items === undefined) return <p>版本加载中…</p>
  if (!items) return <p>版本查询失败</p>
  if (!items.length) return <p>本期暂无可用版本</p>
  return (
    <div className="mt-3 space-y-3">
      {items.map(row => (
        <div key={row.source + row.digest} className="space-y-1 border-l-2 border-[var(--color-border)] pl-3">
          <div className="flex flex-wrap items-center gap-x-4">
            <strong title={row.source}>{row.source.startsWith('legacy_') ? '迁移前快照' : sources[row.source] || row.source}</strong>
            <span>公告 {row.published_at?.slice(0, row.publication_precision === 'second' ? 19 : 10) || '未知'}</span>
            {row.revised_at && row.source !== 'cninfo_original' && <span>来源更新 {row.revised_at.slice(0, 10)}</span>}
            {row.document_url?.startsWith('https://static.cninfo.com.cn/finalpage/') &&
              <a className="text-[var(--color-accent)] underline" target="_blank" rel="noreferrer" href={row.document_url}>查看原文</a>}
          </div>
          <p className="text-xs text-[var(--color-text-secondary)]">
            回测可用 {row.available_at.slice(0, 19)} · 本地记录 {row.observed_at.slice(0, 19)}
          </p>
          <p className="text-xs tabular-nums">营收 {amount(row.revenue)} · 归母净利润 {amount(row.net_profit)} · ROE {row.roe == null ? '—' : row.roe.toFixed(2) + '%'}</p>
        </div>
      ))}
      <p className="text-xs text-[var(--color-text-secondary)]">时间均为北京时间。仅有公告和更新日期时从较晚日期的次日可用。严格回测还要求当时已有本地记录。</p>
    </div>
  )
}

function amount(value?: number) {
  return value == null ? '—' : (value / 1e8).toFixed(2) + ' 亿元'
}

interface Props {
  symbol: string
  period: string
  onChange: (period: string) => void
}

export function FinancialAudit({ symbol, period, onChange }: Props) {
  const { fetchQuality } = useFundamentalApi()
  const [quality, setQuality] = useState<DataQuality | null>()
  useEffect(() => {
    let active = true
    fetchQuality(symbol).catch(() => null).then(data => { if (active) setQuality(data) })
    return () => { active = false }
  }, [symbol, fetchQuality])
  return (
    <div className="mt-4 border-t border-[var(--color-border)] pt-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <label>财报版本
          <select className="ml-2 rounded border border-[var(--color-border)] px-2 py-1" value={period}
            onChange={event => onChange(event.target.value)}>
            <option value="">选择报告期</option>
            {quality?.periods?.map(day => <option key={day}>{day}</option>)}
          </select>
        </label>
        {quality && <span className="text-xs text-[var(--color-text-secondary)]">
          {quality.counts.daily} 条日线 · {quality.counts.verified_valuations} 条估值 · {quality.counts.reports} 期财报 · {quality.counts.versions} 个版本
        </span>}
      </div>
      {period && <Versions key={period} symbol={symbol} period={period} />}
      {quality ? (
        <details className="mt-3">
          <summary className="cursor-pointer">数据质量 · {quality.issues.length} 项待核对</summary>
          <ul className="mt-2 max-h-48 space-y-1 overflow-auto text-xs">
            {quality.issues.map((issue, index) => (
              <li key={index}>{issue.trade_date || '整体'}　{issue.description.replace(/^\[research\] /, '')}</li>
            ))}
          </ul>
        </details>
      ) : <p className="mt-2">{quality === undefined ? '正在检查数据质量…' : '数据质量查询失败'}</p>}
    </div>
  )
}
