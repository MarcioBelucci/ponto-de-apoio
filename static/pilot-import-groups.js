const importForm = document.querySelector('#pilot-import-groups');
const importChecks = [...importForm.querySelectorAll('[data-import-student]')];
const importSelectAll = importForm.querySelector('[data-import-select-all]');
const importApply = importForm.querySelector('[data-import-apply]');

function updateImportSelection() {
    const selected = importChecks.filter(check => check.checked).length;
    importSelectAll.checked = selected === importChecks.length;
    importSelectAll.indeterminate = selected > 0 && !importSelectAll.checked;
    importApply.disabled = selected === 0;
}

importSelectAll.addEventListener('change', () => {
    importChecks.forEach(check => { check.checked = importSelectAll.checked; });
    updateImportSelection();
});
importChecks.forEach(check => check.addEventListener('change', updateImportSelection));
importApply.addEventListener('click', () => {
    const group = importForm.querySelector('[data-import-group]').value;
    const selected = importChecks.filter(check => check.checked);
    selected.forEach(check => {
        check.closest('tr').querySelector('[data-import-row-group]').value = group;
        check.checked = false;
    });
    importForm.querySelector('[data-import-feedback]').textContent = `Programa aplicado a ${selected.length} aluno(s).`;
    updateImportSelection();
});
importForm.querySelectorAll('[data-import-bulk], [data-import-select-cell]').forEach(element => {
    element.hidden = false;
});
updateImportSelection();
