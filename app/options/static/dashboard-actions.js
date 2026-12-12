// Only controls emitted by the dashboard can select one of these named actions.
const dashboardActions = Object.freeze({
  closePasteNewsModal: () => closePasteNewsModal(),
  hideInfrastructureInventory: () => hideInfrastructureInventory(),
  closeEarningsPreview: () => closeEarningsPreview(),
  closeEarningsPreviewAndReport: () => { closeEarningsPreview();closeEarningsReport(); },
  toggleEarningsPreviewFullScreen: () => toggleEarningsPreviewFullScreen(),
  saveOrPrintEarningsPdf: () => saveOrPrintEarningsPdf(),
  saveEarningsReport: () => saveEarningsReport(),
  openEarningsHistory: () => openEarningsHistory(),
  closeEarningsHistory: () => closeEarningsHistory(),
  returnFromEarningsHistory: () => returnFromEarningsHistory(),
  navigateEarningsHistoryNext: () => navigateEarningsHistory(1),
  navigateEarningsHistoryPrevious: () => navigateEarningsHistory(-1),
  removeEarningsHistoryOne: () => removeEarningsHistory(false),
  removeEarningsHistoryAll: () => removeEarningsHistory(true),
  previewEarningsHistoryPrint: () => previewEarningsHistoryPrint(),
  closeEarningsHistoryPrint: () => closeEarningsHistoryPrint(),
  toggleEarningsHistoryPrint: () => toggleEarningsHistoryPrint(),
  printSavedEarningsHistory: () => printSavedEarningsHistory(),
  closeEarningsReport: () => closeEarningsReport(),
  printEarningsReport: () => printEarningsReport(),
  closeOrphanedTickers: () => closeOrphanedTickers(),
  hideSymbols: () => hideSymbols(),
  hideSettings: () => hideSettings(),
  hideDetail: () => hideDetail(),
  analyzeStockQuote: () => analyzeStockQuote(),
  viewCurrentStockReports: () => viewCurrentStockReports(),
  viewCurrentCeoRisk: () => viewCurrentCeoRisk(),
  viewCurrentBuffettReport: () => viewCurrentBuffettReport(),
  printTickerReport: () => printTickerReport(),
  searchTickerNews: () => searchTickerNews(),
  analyzeCallQuote: () => analyzeCallQuote(),
  closeWeeklyTargetPath: () => closeWeeklyTargetPath(),
  closeBuffettReportViewer: () => closeBuffettReportViewer(),
  navigateBuffettReportNext: () => navigateBuffettReport(1),
  deleteBuffettReport: () => deleteBuffettReport(),
  deleteAllBuffettReports: () => deleteAllBuffettReports(),
  navigateBuffettReportPrevious: () => navigateBuffettReport(-1),
  closeCeoRiskReportViewer: () => closeCeoRiskReportViewer(),
  navigateCeoRiskReportNext: () => navigateCeoRiskReport(1),
  deleteCeoRiskReport: () => deleteCeoRiskReport(),
  deleteAllCeoRiskReports: () => deleteAllCeoRiskReports(),
  navigateCeoRiskReportPrevious: () => navigateCeoRiskReport(-1),
  closeStockReportViewer: () => closeStockReportViewer(),
  navigateStockReportNext: () => navigateStockReport(1),
  deleteStockReport: () => deleteStockReport(),
  deleteAllStockReports: () => deleteAllStockReports(),
  navigateStockReportPrevious: () => navigateStockReport(-1),
  hideSymbolAnalysis: () => hideSymbolAnalysis(),
  openFisReview: (button) => openFisReview(button.dataset.dashboardSymbol),
  viewChain: (button) => viewChain(button.dataset.dashboardSymbol),
  viewStockReports: (button) => viewStockReports(button.dataset.dashboardSymbol),
  openWeeklyTargetPath: (button) => openWeeklyTargetPath(button),
  printPreparedTickerReport: () => printPreparedTickerReport(),
  closeTickerReportPreview: () => closeTickerReportPreview(),
});

document.addEventListener('click', event => {
  for (let control = event.target; control instanceof Element; control = control.parentElement) {
    const action = control.dataset.dashboardAction;
    if (!Object.hasOwn(dashboardActions, action)) continue;
    if (control.hasAttribute('data-dashboard-backdrop') && event.target !== control) continue;
    dashboardActions[action](control);
    if (event.cancelBubble) break;
  }
});

document.addEventListener('cancel', event => {
  const action = event.target.dataset?.dashboardCancel;
  if (action === 'closeEarningsHistory') {
    event.preventDefault();
    closeEarningsHistory();
  } else if (action === 'closeEarningsHistoryPrint') {
    event.preventDefault();
    closeEarningsHistoryPrint();
  }
}, true);
