const steps = ['ingredients', 'recipe', 'diary'];
const tabs = [...document.querySelectorAll('.buttons button')];
const screenImage = document.querySelector('#screen');
const language = document.querySelector('.switch');
const alternate = language.getAttribute('href');

function selectStep(index) {
  const {image, alt, copy} = tabs[index].dataset;
  tabs.forEach((button, i) => button.setAttribute('aria-pressed', String(i === index)));
  screenImage.src = image;
  screenImage.alt = alt;
  document.querySelector('#detail').textContent = copy;
  language.href = alternate + '#' + steps[index];
}

tabs.forEach((button, index) => button.addEventListener('click', () => selectStep(index)));
selectStep(Math.max(0, steps.indexOf(location.hash.slice(1))));

const viewer = document.querySelector('.viewer');
const area = viewer.querySelector('.image-area');
const fullImage = area.querySelector('img');
const zoomButton = viewer.querySelector('.magnify');
function setZoom(enabled) {
  area.classList.toggle('zoomed', enabled);
  zoomButton.setAttribute('aria-pressed', String(enabled));
  area.scrollTo((area.scrollWidth - area.clientWidth) / 2, 0);
}
function toggleZoom() {
  setZoom(!area.classList.contains('zoomed'));
}
document.querySelector('.enlarge').addEventListener('click', () => {
  fullImage.src = screenImage.src;
  fullImage.alt = screenImage.alt;
  viewer.querySelector('#viewer-title').textContent = tabs.find(
    button => button.getAttribute('aria-pressed') === 'true'
  ).textContent;
  viewer.showModal();
  setZoom(false);
});
zoomButton.addEventListener('click', toggleZoom);
fullImage.addEventListener('click', toggleZoom);
viewer.querySelector('.dismiss').addEventListener('click', () => viewer.close());
area.addEventListener('click', event => {
  if (event.target === area) viewer.close();
});
