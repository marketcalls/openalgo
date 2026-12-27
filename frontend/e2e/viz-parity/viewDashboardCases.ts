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

/** Charts drawn as rows with fixed columns, at a phone's width and in the /trading panel. */
export const ROW_CHART_CASES: readonly ViewDashboardCase[] = [
  {
    name: 'dashboard-before-after',
    markup: lead(
      'Row([Card("Operating margin, FY25 and FY26", [Dumbbell(["Tata Consultancy", "Infosys", "HCLTech", "Wipro"], [24.6, 21.1, 18.3, 17.1], [25.2, 20.7, 17.9, 17.6], "percent", "FY25", "FY26")], "full")])'
    ),
  },
  {
    name: 'dashboard-intervals',
    markup: lead(
      'Row([Card("GDP growth forecasts", [Intervals(["RBI", "IMF", "World Bank"], [6.8, 6.6, 6.5], [6.4, 6.1, 5.9], [7.2, 7.1, 7.0], "percent", 6.5, "Last year")], "full")])'
    ),
  },
  {
    name: 'dashboard-distribution',
    markup: lead(
      'Row([Card("Salaries by role (Rs)", [Distribution(["Analyst", "Trader", "Developer"], [400000, 500000, 600000], [600000, 900000, 1000000], [800000, 1500000, 1600000], [1100000, 2400000, 2300000], [1800000, 4200000, 3900000], {type: "currency", currency: "INR"})], "full")])'
    ),
  },
  {
    name: 'dashboard-before-after-long',
    markup: lead(
      'Row([Card("Order book", [Dumbbell(["Hindustan Aeronautics Limited", "Larsen & Toubro", "BEL"], [943000000, 1187000000, 256000000], [1250000000, 1012000000, 316000000], {type: "currency", currency: "INR"}, "March", "September")], "full")])'
    ),
  },
  {
    name: 'dashboard-intervals-edge',
    markup: lead(
      'Row([Card("Yield above the ten year bond", [Intervals(["State bonds", "AAA corporate bonds"], [0.42, 0.88], [0.31, 0.7], [0.55, 1.04], "percent", 0.02, "Average of the last five years")], "full")])'
    ),
  },
]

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
