import GoldenRunDialog, { goldenRunKey } from './GoldenRunDialog.jsx'
import { goldenRunApi } from './api.js'

// Golden records run: Refresh Golden Records, Run Matching and Run Survivorship open the same five-step run,
// each on its own step.
export default {
  name: 'golden_run',
  actions: ['refresh_golden', 'run_matching'],
  preload: (node) => ({ key: goldenRunKey(node.uid), fetch: () => goldenRunApi.view(node.uid) }),
  render: ({ node, action, ctx }) => <GoldenRunDialog node={node} ui={action?.ui} ctx={ctx} />,
}
