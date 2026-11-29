(function () {
  const instances = {};

  function destroyIfExists(canvasId) {
    if (instances[canvasId]) {
      instances[canvasId].destroy();
      delete instances[canvasId];
    }
  }

  function renderMovementChart(canvasId, movementData) {
    const ctx = document.getElementById(canvasId);
    if (!ctx || typeof Chart === 'undefined') return;
    destroyIfExists(canvasId);
    instances[canvasId] = new Chart(ctx, {
      type: 'bar',
      data: {
        labels: movementData.labels || [],
        datasets: [
          {
            label: 'Stock In / Receipts',
            data: movementData.inbound || [],
            backgroundColor: 'rgba(5, 150, 105, 0.78)',
            borderRadius: 4,
          },
          {
            label: 'Stock Out',
            data: movementData.outbound || [],
            backgroundColor: 'rgba(220, 38, 38, 0.78)',
            borderRadius: 4,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { position: 'top' },
        },
        scales: {
          y: { beginAtZero: true, ticks: { precision: 0 } },
        },
      },
    });
  }

  function renderDistributionChart(canvasId, distData) {
    const ctx = document.getElementById(canvasId);
    if (!ctx || typeof Chart === 'undefined') return;
    destroyIfExists(canvasId);
    instances[canvasId] = new Chart(ctx, {
      type: 'doughnut',
      data: {
        labels: distData.categories || [],
        datasets: [
          {
            label: 'Inventory Valuation (£)',
            data: distData.category_values || [],
            backgroundColor: [
              '#2563eb',
              '#059669',
              '#d97706',
              '#7c3aed',
              '#0891b2',
              '#db2777',
            ],
            borderWidth: 2,
            borderColor: '#ffffff',
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { position: 'right' },
        },
      },
    });
  }

  function renderStatusBarChart(canvasId, labels, values, title) {
    const ctx = document.getElementById(canvasId);
    if (!ctx || typeof Chart === 'undefined') return;
    destroyIfExists(canvasId);
    instances[canvasId] = new Chart(ctx, {
      type: 'bar',
      data: {
        labels,
        datasets: [
          {
            label: title,
            data: values,
            backgroundColor: '#2563eb',
            borderRadius: 5,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: { y: { beginAtZero: true } },
      },
    });
  }

  window.IMSCharts = {
    renderMovementChart,
    renderDistributionChart,
    renderStatusBarChart,
  };
})();
