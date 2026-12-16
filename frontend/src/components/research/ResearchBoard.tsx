import { lazy, Suspense, useEffect, useState } from 'react'
import { useFundamentalApi, type FinancialReport, type ValuationData } from '@/hooks/useFundamentalApi'
import type { MainTab } from '@/types'
import type { CardType } from '@/lib/cardPrompts'
import { FinancialAudit } from './FinancialAudit'

const KLineCard = lazy(() => import('../technical/KLineCard').then(({ KLineCard }) => ({ default: KLineCard })))

interface Props {
  symbol: string
  activeTab: MainTab
  onSymbolChange: (symbol: string) => void
  onAiAnalyze: (type: CardType) => void
}

function format(value: number | null, divisor = 1) {
  return value == null || !Number.isFinite(value) ? '—' : (value / divisor).toFixed(2)
}

function Financials({ symbol }: { symbol: string }) {
  const { fetchFinancialReport, fetchValuation } = useFundamentalApi()
  const [report, setReport] = useState<FinancialReport | null>()
  const [valuation, setValuation] = useState<ValuationData | null>()
  const [period, setPeriod] = useState('')
  useEffect(() => {
    let active = true
    const timer = setTimeout(() => {
      fetchFinancialReport(symbol).catch(() => null).then((data) => { if (active) setReport(data) })
      fetchValuation(symbol).catch(() => null).then((data) => { if (active) setValuation(data) })
    }, 150)
    return () => { active = false; clearTimeout(timer) }
  }, [symbol, fetchFinancialReport, fetchValuation])

  return (
    <div className="flex flex-col gap-4">
      <section className="overflow-x-auto rounded-xl border border-[var(--color-border)] bg-white p-5">
        <h2 className="mb-4 text-lg font-semibold">财务报告</h2>
        {report ? (
          <table className="w-full whitespace-nowrap text-right text-sm tabular-nums">
            <thead className="text-[var(--color-text-secondary)]">
              <tr>{['报告期', '营业总收入（亿元）', '归母净利润（亿元）', '经营现金流净额（亿元）', 'ROE（%）'].map((label) =>
                <th key={label} className="px-2 py-3 font-medium first:text-left">{label}</th>)}</tr>
            </thead>
            <tbody>{report.reports.map((row) => (
              <tr className="border-t border-[var(--color-border)]" key={row.report_date}>
                <td className="px-2 py-3 text-left">
                  <button className="text-[var(--color-accent)] underline underline-offset-4"
                    title="查看财报版本" onClick={() => setPeriod(row.report_date)}>{row.report_date}</button>
                </td>
                <td className="px-2">{format(row.revenue, 1e8)}</td>
                <td className="px-2">{format(row.net_profit, 1e8)}</td>
                <td className="px-2">{format(row.cash_flow_op, 1e8)}</td>
                <td className="px-2">{format(row.roe)}</td>
              </tr>
            ))}</tbody>
          </table>
        ) : <p>{report === undefined ? '财报加载中…' : '暂无可用财报'}</p>}
        {report !== undefined && valuation !== undefined &&
          <FinancialAudit symbol={symbol} period={period} onChange={setPeriod} />}
      </section>
      <section className="rounded-xl border border-[var(--color-border)] bg-white p-5">
        <h2 className="mb-4 text-lg font-semibold">估值快照</h2>
        {valuation ? (
          <>
            <p className="mb-4 text-sm text-[var(--color-text-secondary)]">{valuation.trade_date} · {valuation.source || '来源未标注'}</p>
            <dl className="grid grid-cols-2 gap-4 xl:grid-cols-4">
              {Object.entries({
                '收盘价（元）': format(valuation.close_price),
                '滚动市盈率（TTM）': format(valuation.pe_ttm),
                '静态市盈率': format(valuation.pe_static),
                '市销率（TTM）': format(valuation.ps_ttm),
                '市净率': format(valuation.pb),
                '总市值（亿元）': format(valuation.market_cap, 1e8),
              }).map(([name, value]) => (
                <div key={name}><dt className="text-sm text-[var(--color-text-secondary)]">{name}</dt>
                  <dd className="mt-1 text-xl font-semibold tabular-nums">{value}</dd></div>
              ))}
            </dl>
          </>
        ) : <p>{valuation === undefined ? '估值加载中…' : '暂无可用估值'}</p>}
      </section>
      <p className="text-xs text-[var(--color-text-secondary)]">报告期为财务数据所属期间。实际披露时间请核对原公告。缺失指标显示为「—」。</p>
    </div>
  )
}

export default function ResearchBoard({ symbol, activeTab, onSymbolChange, onAiAnalyze }: Props) {
  const valid = /^\d{6}(\.(SH|SZ|BJ))?$/i.test(symbol)
  const chart = activeTab === 'technical'
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-auto p-5">
      <div className="flex flex-wrap items-center gap-3">
        <label htmlFor="research-symbol">股票代码</label>
        <input id="research-symbol" className="w-36 rounded-md border border-[var(--color-border)] bg-white px-3 py-2"
          value={symbol} onChange={(e) => onSymbolChange(e.target.value.trim().toUpperCase())} />
        <button className="ml-auto rounded-md bg-[var(--color-accent)] px-4 py-2 text-sm text-white disabled:opacity-50"
          disabled={!valid} onClick={() => onAiAnalyze(chart ? 'technical' : 'financial')}>AI 分析</button>
      </div>
      {!valid ? <p>请输入六位 A 股代码，也可从自选股选择。</p> : chart ? (
        <div className="min-h-[420px] flex-1 rounded-xl bg-white p-4">
          <Suspense fallback="加载行情…"><KLineCard key={symbol} symbol={symbol} /></Suspense>
        </div>
      ) : <Financials key={symbol} symbol={symbol} />}
    </div>
  )
}
