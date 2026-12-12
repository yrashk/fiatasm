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
