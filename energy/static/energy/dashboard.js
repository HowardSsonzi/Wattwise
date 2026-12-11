document.addEventListener("DOMContentLoaded", () => {
    const analysisData = document.getElementById("ai-analysis-markdown-data");
    const analysisTarget = document.getElementById("ai-analysis-rendered");
    if (analysisData && analysisTarget) {
        try {
            const markdown = JSON.parse(analysisData.textContent);
            if (window.WattWiseMarkdown) {
                window.WattWiseMarkdown.render(markdown, analysisTarget);
            } else {
                analysisTarget.textContent = markdown;
            }
        } catch (error) {
            analysisTarget.textContent = "The analysis could not be formatted.";
            console.error("Could not format the AI analysis.");
        }
    }

    const analysisForm = document.getElementById("ai-analysis-form");
    if (analysisForm) {
        analysisForm.addEventListener("submit", () => {
            const button = document.getElementById("ai-analysis-button");
            const loading = document.getElementById("ai-analysis-loading");
            if (button && loading) {
                button.disabled = true;
                loading.hidden = false;
            }
        });
    }

    document.querySelectorAll(".js-consumption-bar").forEach((bar) => {
        const percent = Number(bar.dataset.percent);
        const safePercent = Number.isFinite(percent)
            ? Math.min(100, Math.max(0, percent))
            : 0;
        bar.style.width = `${safePercent}%`;
        bar.setAttribute("aria-valuenow", String(Math.round(safePercent)));
    });

    const canvas = document.getElementById("energy-history-chart");
    const dataElement = document.getElementById("energy-history-data");
    if (!canvas || !dataElement) {
        return;
    }

    let history;
    try {
        history = JSON.parse(dataElement.textContent);
    } catch (error) {
        console.error("Could not read the energy history chart data.", error);
        return;
    }

    const drawChart = () => {
        const width = canvas.clientWidth;
        const height = canvas.clientHeight;
        if (!width || !height) {
            return;
        }

        const ratio = window.devicePixelRatio || 1;
        canvas.width = width * ratio;
        canvas.height = height * ratio;
        const context = canvas.getContext("2d");
        context.setTransform(ratio, 0, 0, ratio, 0, 0);
        context.clearRect(0, 0, width, height);

        const padding = { top: 12, right: 12, bottom: 36, left: 52 };
        const chartWidth = width - padding.left - padding.right;
        const chartHeight = height - padding.top - padding.bottom;
        const maximum = Math.max(
            0.1,
            ...history.map((day) => Number(day.manual) + Number(day.simulated)),
        );
        const scaleMaximum = Math.ceil(maximum * 10) / 10;
        const chartStyles = getComputedStyle(document.documentElement);
        const gridColor = chartStyles.getPropertyValue("--color-border").trim();
        const labelColor = chartStyles.getPropertyValue("--color-text-secondary").trim();
        const manualColor = chartStyles.getPropertyValue("--color-chart-manual").trim();
        const simulatedColor = chartStyles.getPropertyValue("--color-chart-simulated").trim();

        context.font = "12px system-ui, sans-serif";
        context.textAlign = "right";
        context.textBaseline = "middle";
        for (let step = 0; step <= 4; step += 1) {
            const value = (scaleMaximum * step) / 4;
            const y = padding.top + chartHeight - (chartHeight * step) / 4;
            context.strokeStyle = gridColor;
            context.beginPath();
            context.moveTo(padding.left, y);
            context.lineTo(width - padding.right, y);
            context.stroke();
            context.fillStyle = labelColor;
            context.fillText(value.toFixed(2), padding.left - 8, y);
        }

        const slotWidth = chartWidth / history.length;
        const barWidth = Math.min(42, slotWidth * 0.62);
        history.forEach((day, index) => {
            const x = padding.left + slotWidth * index + (slotWidth - barWidth) / 2;
            let bottom = padding.top + chartHeight;
            [
                { value: Number(day.manual), color: manualColor },
                { value: Number(day.simulated), color: simulatedColor },
            ].forEach((segment) => {
                const segmentHeight = (segment.value / scaleMaximum) * chartHeight;
                bottom -= segmentHeight;
                context.fillStyle = segment.color;
                context.fillRect(x, bottom, barWidth, segmentHeight);
            });
            context.fillStyle = labelColor;
            context.textAlign = "center";
            context.textBaseline = "top";
            context.fillText(day.label, x + barWidth / 2, height - padding.bottom + 12);
        });
    };

    drawChart();
    window.addEventListener("resize", drawChart);
});
