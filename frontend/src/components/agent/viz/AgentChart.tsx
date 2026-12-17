/**
 * A view's Chart: the Intelligent UI library's own Chart, drawn by
 * @openuidev/react-components, given its rows named and dated for a trader
 * (`libraryChartArgs`).
 */

import { library } from '@openuidev/intelligent-ui-library'
import type { ComponentRenderer } from '@openuidev/react-lang'
import { useMemo } from 'react'
import { type LibraryChartArgs, libraryChartArgs, type ViewChartArgs } from '@/lib/agent/chartAxes'

const LibraryChart = library.components.Chart.component as ComponentRenderer<LibraryChartArgs>

export const AgentChart: ComponentRenderer<ViewChartArgs> = ({
  props,
  renderNode,
  statementId,
}) => {
  const args = useMemo(() => libraryChartArgs(props), [props])
  return <LibraryChart props={args} renderNode={renderNode} statementId={statementId} />
}
