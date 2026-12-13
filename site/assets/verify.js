// Illustrate the effect of swapping the operands of x86 ADD.
const demo = document.querySelector('#execution .v-demo');
const choices = demo.querySelectorAll('[data-dest]');
for (const button of choices) {
  button.addEventListener('click', () => {
    const swapped = button.dataset.dest === 'rsi';
    for (const option of choices) {
      option.setAttribute('aria-pressed', String(option === button));
    }
    demo.classList.toggle('mismatch', swapped);
    demo.querySelector('#v-rdi').textContent = swapped ? '7' : '12';
    demo.querySelector('#v-rsi').textContent = swapped ? '12' : '5';
    demo.querySelector('#v-insn').textContent = swapped ? 'add rsi, rdi' : 'add rdi, rsi';
    demo.querySelector('#v-match').textContent = swapped ? 'Wrong register' : 'Both match';
  });
}

// Recorded with opt-x64.quotient and the temporary fault from property_check_test.py.
const quotient = document.querySelector('.v-quotient');
const cases = {
  example: ['3', '10', '3', 'The old code leaves the dividend in r0.'],
  hidden: ['0', '0', '0', 'This input hides the bug. The dividend already equals the quotient.'],
  small: ['0', '1', '0', 'The reduced case still catches the missing copy.'],
  skip: ['–', '–', '–', 'The assumption excludes zero divisors before execution.'],
};
const inputs = quotient.querySelectorAll('[data-case]');
for (const button of inputs) {
  button.addEventListener('click', () => {
    for (const other of inputs) other.setAttribute('aria-pressed', String(button === other));
    const row = cases[button.dataset.case];
    quotient.querySelectorAll('.v-outcomes b').forEach((cell, i) => {
      cell.textContent = row[i];
    });
    quotient.classList.toggle('same', row[0] === row[1]);
    quotient.querySelector('.v-verdict').textContent = row[3];
  });
}

// Older links point directly at sections that now start collapsed.
function revealSection() {
  const section = document.getElementById(location.hash.slice(1));
  if (section?.matches('details.v-expand')) {
    section.open = true;
    section.scrollIntoView();
  }
}
window.addEventListener('hashchange', revealSection);
revealSection();
