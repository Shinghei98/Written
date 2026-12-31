(() => {
 const get = selector => document.querySelector(selector);
 const header = get('.header');
 const opener = get('.toggle');
 const menu = get('#smallnav');
 const notice = get('.notice');
 function pin() {
   header.classList.toggle('pinned', scrollY >= notice.offsetHeight);
 }
 function setMenu(open) {
   menu.hidden = !open;
   opener.setAttribute('aria-expanded',String(open));
 }
 pin();
 addEventListener('scroll',pin,{passive:true});
 addEventListener('resize',()=>{pin(); if (innerWidth>880) setMenu(false)});
 opener.addEventListener('click',()=>setMenu(menu.hidden));
 document.addEventListener('click',e=>{if(!opener.contains(e.target))setMenu(false)});
 document.addEventListener('focusin',e=>{if(!header.contains(e.target)) setMenu(false)});
 document.addEventListener('keydown',e=>{
   if(e.key==='Escape'&&!menu.hidden){setMenu(false);opener.focus()}
 });
 const intro=get('.intro'), mark=intro.querySelector('img');
 get('.watch').addEventListener('click',()=>{
   mark.src=mark.dataset.src;
   intro.showModal();
 });
 intro.addEventListener('close',()=>mark.removeAttribute('src'));
 intro.addEventListener('click',e=>{if(e.target===intro)intro.close()});
})();
