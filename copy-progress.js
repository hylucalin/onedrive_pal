'use strict';
function managedCopyTotals(state) {
  const total = Math.max(0, state.total_bytes || 0);
  const verified = Math.min(total, Math.max(0, state.completed_bytes || 0));
  const active = state.active_files?.length ? state.active_files : state.current_path ? [state] : [];
  let pending = 0;
  const fullDataPhases = new Set(['verifying newly written data','committing verified file',
    'checking portable commit prefix','committing verified data on exFAT',
    'verifying committed destination','verifying existing destination']);
  for (const file of active) {
    const size = Math.max(0, file.current_total_bytes || 0);
    const current = Math.min(size, Math.max(0, file.current_bytes || 0));
    if (fullDataPhases.has(file.phase)) pending += size;
    else if (file.phase === 'copying' || file.phase === 'checking resumable prefix' || file.phase === 'checking retained verified partial') pending += current;
  }
  const present = Math.min(total, verified + pending);
  return {total, verified, present, pending:present-verified,
    presentPercent:total ? 100*present/total : 0,
    verifiedPercent:total ? 100*verified/total : 0};
}
if (typeof module !== 'undefined') module.exports = { managedCopyTotals };
