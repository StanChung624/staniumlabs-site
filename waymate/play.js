// Share this language's WayMate section so passengers can choose either game.
const copyLink = document.querySelector('#play [data-copy]');
if (copyLink && navigator.clipboard?.writeText) {
  const status = document.querySelector('#play output');
  const english = document.documentElement.lang === 'en';
  copyLink.hidden = false;
  copyLink.addEventListener('click', async () => {
    const url = new URL('./', location.href);
    url.hash = 'play';
    try {
      await navigator.clipboard.writeText(url.href);
      status.textContent = english ? 'Link copied' : '已複製遊戲專區連結';
    } catch {
      status.textContent = url.href;
    }
  });
}
