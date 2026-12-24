(() => {
  const read = (card, selector) => card.querySelector(selector)?.innerText.trim() || '';
  let cards;
  if (location.hostname === 'www.liepin.com') {
    cards = [...document.querySelectorAll('a[data-nick="job-detail-job-info"]')].map(a => ({
      url: a.href.split('?')[0],
      title: read(a, '.job-title-box > .ellipsis-1'),
      company: read(a.closest('.job-detail-box'), '.company-name'),
      city: read(a, '.job-dq-box .ellipsis-1'),
      tags: read(a, '.job-labels-box')
    }));
  } else if (location.hostname === 'www.nowcoder.com') {
    cards = [...document.querySelectorAll('.job-card-item')].map(card => ({
      url: card.querySelector('a[href*="/jobs/detail/"]')?.href.split('?')[0],
      title: read(card, '.job-name'), company: read(card, '.company-name'),
      city: read(card, '.job-info-item'), salary: read(card, '.job-salary'),
      fields: [...card.querySelectorAll('.job-info-item')].map(e => e.innerText.trim()),
      tags: [...card.querySelectorAll('.job-info-item')].map(e => e.innerText.trim()).join(' ')
    }));
  } else if (location.hostname === 'www.shixiseng.com') {
    cards = [...document.querySelectorAll('.intern-detail')].filter(c => c.getClientRects().length).map(card => ({
      url: card.querySelector('.intern-detail__job a.title')?.href.split('?')[0],
      title: read(card, '.intern-detail__job a.title'), company: read(card, '.intern-detail__company .title'),
      city: read(card, '.city'), tags: read(card, '.intern-detail__job .tip'), salary: read(card, '.day')
    }));
  }
  return JSON.stringify(cards || []);
})()
