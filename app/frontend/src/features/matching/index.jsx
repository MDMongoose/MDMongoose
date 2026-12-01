import RecordMatchingDialog from './RecordMatchingDialog.jsx'
import ReviewDialog, { reviewKey } from './ReviewDialog.jsx'
import { matchingApi } from './api.js'

// Matching: the steward review queue and fixes on single records. The Match Rule is edited in
// Golden record setup (golden_setup) and run in Golden records run (golden_run).
export default {
  name: 'matching',
  actions: ['review_matches', 'record_matching', 'golden_matching'],
  preload: (node, action) => (action?.ui === 'review_matches'
    ? { key: reviewKey(node.uid), fetch: () => matchingApi.matchReview(node.uid, 'open') } : null),
  render: ({ node, action, ctx }) => {
    const closeRefresh = (changed) => { ctx.close(); if (changed) ctx.refresh() }   // nothing changed: nothing to refresh
    if (action?.ui === 'review_matches') return <ReviewDialog node={node} onClose={closeRefresh} />
    return <RecordMatchingDialog node={node} onClose={closeRefresh} onGo={(uid) => { ctx.close(); ctx.go(uid) }} />
  },
}
