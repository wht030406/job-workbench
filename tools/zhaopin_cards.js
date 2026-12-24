(async () => {
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
  const results = [];
  const cards = [...document.querySelectorAll('.job-card')];
  const originalLink = () => document.querySelector('.job-detail-panel a[href*="/jobdetail/"]')?.href?.split('?')[0] || '';
  for (const card of cards.slice(0, 20)) {
    const titleNode = card.querySelector('.job-card__title-main .vue-clamp__text');
    const title = titleNode?.getAttribute('aria-label')?.trim() || titleNode?.textContent.trim();
    const company = card.querySelector('.job-card__company-name')?.textContent.trim();
    const city = card.querySelector('.job-card__location')?.textContent.trim();
    const campus = /实习|校招|应届|校园招聘|春招|秋招|\d{2}届|管培/;
    if (!company || !city || (title && !campus.test(title))) continue;
    const previous = card.classList.contains('job-card--active') ? '' : originalLink();
    card.click();
    let stable = '';
    for (let attempt = 0; attempt < 12; attempt++) {
      await pause(120);
      const shown = document.querySelector('.job-detail-panel .job-detail-summary__title-text')?.textContent.trim();
      const url = originalLink();
      if (!shown || (title && shown !== title) || !url || url === previous || !card.classList.contains('job-card--active')) continue;
      if (stable === url + shown) {
        if (campus.test(shown)) results.push({title: shown, company, city, url});
        break;
      }
      stable = url + shown;
    }
  }
  return JSON.stringify(results);
})()
