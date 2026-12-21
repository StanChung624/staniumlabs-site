const dialog = document.querySelector('dialog');
const shots = [...document.querySelectorAll('.shot')];
const photo = dialog.querySelector('img');
let current;
function show(index) {
  current = (index + shots.length) % shots.length;
  photo.src = shots[current].href;
  photo.alt = shots[current].querySelector('img').alt;
  dialog.querySelector('output').textContent = (current + 1) + ' / ' + shots.length;
}
if (dialog.showModal) {
  shots.forEach((link, i) => link.addEventListener('click', event => {
    if (event.metaKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    show(i);
    dialog.showModal();
  }));
  dialog.querySelector('.prev').onclick = () => show(current - 1);
  dialog.querySelector('.next').onclick = () => show(current + 1);
  dialog.querySelector('.close').onclick = () => dialog.close();
  dialog.onclick = event => { if (event.target === dialog) dialog.close(); };
  dialog.onkeydown = event => {
    if (event.key === 'ArrowLeft') show(current - 1);
    if (event.key === 'ArrowRight') show(current + 1);
  };
  let startX;
  photo.ontouchstart = e => { startX = e.touches[0].clientX; };
  photo.ontouchend = e => {
    const delta = e.changedTouches[0].clientX - startX;
    if (Math.abs(delta) > 45) show(current + (delta > 0 ? -1 : 1));
  };
}
