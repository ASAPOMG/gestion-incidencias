(function () {
  "use strict";

  const dataElement = document.getElementById("dashboard-chart-data");
  if (!dataElement || typeof window.Chart === "undefined") {
    return;
  }

  const data = JSON.parse(dataElement.textContent);
  const palette = ["#2864bc", "#6252ad", "#d8841c", "#098779", "#385575", "#bd4566"];

  function renderChart(id, dataset, type) {
    const canvas = document.getElementById(id);
    if (!canvas || dataset.values.length === 0) {
      return;
    }
    new window.Chart(canvas, {
      type: type,
      data: {
        labels: dataset.labels,
        datasets: [{
          label: "Incidencias",
          data: dataset.values,
          backgroundColor: dataset.values.map(function (_value, index) {
            return palette[index % palette.length];
          }),
          borderWidth: 1
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        indexAxis: type === "bar" ? "y" : "x",
        plugins: {
          legend: { display: type === "doughnut", position: "bottom" }
        },
        scales: type === "bar" ? {
          x: { beginAtZero: true, ticks: { precision: 0 } }
        } : {}
      }
    });
  }

  renderChart("states-chart", data.states, "doughnut");
  renderChart("categories-chart", data.categories, "bar");
  renderChart("locations-chart", data.locations, "bar");
}());
