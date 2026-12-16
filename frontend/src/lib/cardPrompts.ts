/** 仅保留投研页已接入真实数据的分析入口。 */
export const CARD_PROMPTS = {
  technical: (symbol: string) =>
    `请分析股票 ${symbol} 的 K 线走势，说明关键支撑位、压力位、风险和判断失效的条件。请注明行情日期，缺少的数据请明确标注。`,
  financial: (symbol: string) =>
    `请分析股票 ${symbol} 的盈利能力和现金流，列出使用的报告期、财务指标口径与数据来源。缺少的数据请明确标注。`,
}
export type CardType = keyof typeof CARD_PROMPTS
