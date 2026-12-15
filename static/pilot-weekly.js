const mentorPicker = document.querySelector('[data-mentor-picker]');

if (mentorPicker) {
    mentorPicker.addEventListener('change', () => mentorPicker.form.requestSubmit());
}

const progressPanel = document.querySelector('[data-goal-progress]');

if (progressPanel) {
    let latestRequest = 0;
    document.addEventListener('ponto:autosave', async (event) => {
        if (event.target.elements.field.value !== 'follow_up_day') {
            return;
        }
        const request = ++latestRequest;
        try {
            const response = await fetch(progressPanel.dataset.goalProgress);
            if (!response.ok) {
                return;
            }
            const {goals} = await response.json();
            if (request !== latestRequest) {
                return;
            }
            for (const goal of goals) {
                progressPanel.querySelector(`[data-goal-count="${goal.day}"]`).textContent = `${goal.completed}/${goal.target}`;
                const bar = progressPanel.querySelector(`[data-goal-bar="${goal.day}"]`);
                bar.max = goal.target || 1;
                bar.value = goal.completed;
            }
        } catch {
            // The follow-up is saved. Refreshing the page will retrieve the current totals.
        }
    });
}
