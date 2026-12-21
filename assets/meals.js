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
