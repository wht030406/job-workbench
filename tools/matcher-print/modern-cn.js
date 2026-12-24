(data) => {
  const root = document.querySelector('.resume-print');
  const sections = [...root.querySelectorAll('[data-resume-section]')];
  const skills = data.additional?.technicalSkills ?? [];
  const skillsOnly = !['languages', 'awards', 'certificationsTraining'].some(
    key => data.additional?.[key]?.length
  );
  const skillSection = sections.find(section => skills.length && skills.every(
    skill => section.textContent.includes(skill)
  ));
  if (skillsOnly && skillSection && skills.every(skill => skill.includes('　'))) {
    const heading = skillSection.querySelector('h3');
    const list = document.createElement('dl');
    list.className = 'engineering-skills';
    for (const skill of skills) {
      const split = skill.indexOf('　');
      const row = document.createElement('div');
      const term = document.createElement('dt');
      const detail = document.createElement('dd');
      term.textContent = skill.slice(0, split);
      detail.textContent = skill.slice(split + 1);
      row.append(term, detail);
      list.append(row);
    }
    if (heading) skillSection.replaceChildren(heading, list);
  }
  for (const li of root.querySelectorAll('li')) {
    if (li.children.length || !li.textContent.includes('　')) continue;
    const [label, ...rest] = li.textContent.split('　');
    if (label.length > 16 || !rest.length) continue;
    const bold = document.createElement('strong');
    bold.textContent = label;
    li.replaceChildren(bold, document.createTextNode('　' + rest.join('　')));
  }
  // Give long masters dedicated project and results pages. Short job versions flow naturally.
  if (data.personalProjects?.length >= 5 && data.workExperience?.length >= 2) {
    const names = ['personalProjects', 'custom_publications'].map(key =>
      data.sectionMeta?.find(meta => meta.key === key)?.displayName
    );
    for (const section of sections) {
      if (names.includes(section.querySelector('h3')?.textContent)) section.classList.add('engineering-new-page');
    }
  }
  const style = document.createElement('style');
  style.textContent = `
    .resume-print, .resume-print * {font-family: "Microsoft YaHei", Arial, sans-serif !important;}
    .resume-print {color: #233844;}
    .resume-print header {text-align:left; border-bottom: 1.5pt solid #225969; padding-bottom:9pt;}
    .resume-print header div {justify-content:flex-start;}
    .resume-print header div:empty {display:none;}
    .resume-print h1 {color:#193440; letter-spacing:.08em;}
    .resume-print [data-resume-section] > h3 {color:#185260 !important; border-bottom: .7pt solid #9ab6bb !important;
      letter-spacing:.06em; padding-bottom:3pt; margin:0 0 6pt;}
    .resume-print [data-resume-section] {margin-bottom:12pt;}
    .resume-print [data-resume-item] {margin-bottom:5pt;}
    .resume-print p, .resume-print li, .engineering-skills dd {line-height:1.52;}
    .engineering-skills {margin:0;}
    .engineering-skills > div {break-inside:avoid; margin-bottom:5pt;}
    .engineering-skills dt {font-weight:700;color:#244851;}
    .engineering-skills dd {margin:1pt 0 0;}
    .engineering-new-page {break-before:page !important;}
  `;
  document.head.append(style);
}
