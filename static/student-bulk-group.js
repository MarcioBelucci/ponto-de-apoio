const groupForm = document.querySelector('#student-bulk-group');
const groupPanel = groupForm.closest('details');
const selectPage = groupForm.querySelector('[data-student-select-page]');
const selectionCount = groupForm.querySelector('[data-student-selection-count]');
const groupChoice = groupForm.elements.namedItem('student_group');
const applyButton = groupForm.querySelector('button[type="submit"]');
const studentChecks = Array.from(groupForm.elements).filter(control => control.name === 'student_ids');

function updateSelection() {
    const checked = studentChecks.filter(control => control.checked).length;
    selectPage.checked = checked === studentChecks.length;
    selectPage.indeterminate = checked > 0 && !selectPage.checked;
    selectionCount.textContent = checked === 1 ? '1 aluno selecionado' : `${checked} alunos selecionados`;
    applyButton.disabled = checked === 0 || !groupChoice.value;
}

selectPage.addEventListener('change', () => {
    studentChecks.forEach(control => { control.checked = selectPage.checked; });
    updateSelection();
});
studentChecks.forEach(control => control.addEventListener('change', updateSelection));
groupChoice.addEventListener('change', updateSelection);
groupPanel.addEventListener('toggle', () => {
    if (groupPanel.open) {
        return;
    }
    groupForm.reset();
    updateSelection();
});
groupForm.querySelector('[data-student-bulk-selection]').hidden = false;
updateSelection();
