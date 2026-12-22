/**
 * `render_ui` programs rooted at Dashboard that the parity page draws twice:
 * once by the dashboard library as OpenUI ships it, and once as a view in
 * OpenAlgo's chat.
 */

export interface ViewDashboardCase {
  name: string
  markup: string
}

const lead = (cards: string) => `root = Dashboard([lead])\nlead = Section("", [${cards}])`

export const VIEW_DASHBOARD_CASES: readonly ViewDashboardCase[] = [
  {
    name: 'dashboard-shareholding-donut',
    markup: lead(
      'Row([Card("RELIANCE shareholding", [Donut(["Promoters", "FIIs", "DIIs", "Public"], [50.1, 19.2, 19.5, 11.2], "percent")], "half", "Percent of shares, latest quarter")])'
    ),
  },
  {
    name: 'dashboard-typed-revenue',
    markup: lead(
      'Kpis([Kpi("Revenue, Q2 FY27", 64259, {type: "number", suffix: " cr"}, 63437)]), Row([Card("TCS revenue by quarter", [TimeSeries(["Q3 FY26", "Q4 FY26", "Q1 FY27", "Q2 FY27"], [Series("Revenue", [60583, 62613, 63437, 64259])], "bar", {type: "number", suffix: " cr"})], "full", "Rs crore")])'
    ),
  },
  {
    name: 'dashboard-market-cap-ranking',
    markup: lead(
      'Row([Card("IT companies by market cap", [Leaderboard(["TCS", "Infosys", "HCLTech", "Wipro"], [13.9, 7.8, 4.6, 2.7], {type: "number", suffix: " L Cr"})], "half", "Rs lakh crore")])'
    ),
  },
  {
    name: 'dashboard-holders-over-time',
    markup: lead(
      'Row([Card("RELIANCE holders by quarter", [TimeSeries(["2026-03", "2026-06", "2026-09"], [Series("Promoters", [50.3, 50.1, 50.1]), Series("Institutions", [38.4, 38.6, 38.7]), Series("Public", [11.3, 11.3, 11.2])], "area", "percent", "percent")], "full", "Percent of shares")])'
    ),
  },
  {
    name: 'dashboard-results-table',
    markup: lead(
      'Row([Card("Results", [Table([Column("Quarter", ["Q3 FY26", "Q4 FY26", "Q1 FY27", "Q2 FY27"], "primary"), Column("Revenue", [60583, 62613, 63437, 64259], "number", "number"), Column("Margin", [24.1, 24.5, 24.9, 25.2], "number", "percent")])], "full")])'
    ),
  },
]
