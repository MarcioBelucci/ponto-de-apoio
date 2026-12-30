for (const picker of document.querySelectorAll('[data-mentor-picker], [data-weekly-page-size]')) {
    picker.addEventListener('change', () => picker.form.requestSubmit());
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

                const list = progressPanel.querySelector(`[data-goal-students="${goal.day}"]`);
                const empty = progressPanel.querySelector(`[data-goal-empty="${goal.day}"]`);
                const students = goal.students.map(student => {
                    const item = document.createElement('li');
                    const link = document.createElement('a');
                    const destination = new URL(student.url, window.location.origin);
                    destination.searchParams.set('from_weekly', progressPanel.dataset.weeklyReturn);
                    link.href = destination.href;
                    link.textContent = student.name;
                    item.append(link);
                    if (student.ended_at) {
                        const label = document.createElement('small');
                        label.textContent = ' · Atribuição encerrada';
                        item.append(label);
                    }
                    return item;
                });
                list.replaceChildren(...students);
                list.hidden = students.length === 0;
                empty.hidden = students.length > 0;
            }
        } catch {
            // The follow-up is saved. Refreshing the page will retrieve the current totals.
        }
    });
}
