(() => {
 const get = selector => document.querySelector(selector);
 const header=get('.header');
 // Wait for the clock to move. A play event can fire while iOS is still at 0:00.
 const film=get('#demo'), startFilm=get('.play-film'), retry=get('.film-retry');
 const help=get('.film-help'), playStatus=get('.film-status');
 const mp4=film.getAttribute('src');
 // Chromium reports HLS support but can fail to parse a backward seek.
 // Use the range-enabled MP4 there and native streaming in Apple browsers.
 const stream=navigator.vendor==='Apple Computer, Inc.' &&
   film.canPlayType('application/vnd.apple.mpegurl') && film.dataset.stream;
 let useStream=Boolean(stream), playTimer, attempt=0;
 film.controls=false;
 startFilm.hidden=false;

 function offerRetry(message){
   clearTimeout(playTimer);
   startFilm.hidden=true;
   help.hidden=false;
   playStatus.textContent=message;
 }
 function failed(){
   offerRetry('The video couldn’t play.');
 }
 function watchStartup(){
   clearTimeout(playTimer);
   playTimer=setTimeout(()=>offerRetry('The video is taking a while to load.'),8000);
 }
 function playFilm(){
   const id=++attempt;
   // Set the source and play within the same tap. No stream requests on page load.
   const url=useStream ? stream : mp4;
   if(film.getAttribute('src')!==url) film.src=url;
   else if(id>1 || film.error) film.load();
   help.hidden=true;
   startFilm.disabled=true;
   startFilm.hidden=false;
   startFilm.querySelector('span').hidden=true;
   startFilm.querySelector('.loading').hidden=false;
   watchStartup();
   film.play().catch(()=>{if(attempt===id) failed()});
 }
 startFilm.addEventListener('click',playFilm);
 retry.addEventListener('click',()=>{
   if(stream)useStream=!useStream;
   playFilm();
 });
 film.addEventListener('error',failed);
 film.addEventListener('waiting',()=>{if(!film.paused)watchStartup()});
 film.addEventListener('timeupdate',()=>{
   if(film.paused || film.seeking || film.currentTime<=0)return;
   clearTimeout(playTimer);
   if(startFilm.hidden && help.hidden)return;
   film.controls=true;
   startFilm.hidden=true;
   help.hidden=true;
   if(document.activeElement===document.body)film.focus({preventScroll:true});
 });
 film.addEventListener('ended',()=>{
   clearTimeout(playTimer);
   if(!document.fullscreenElement && !film.webkitDisplayingFullscreen){
     film.controls=false;
     startFilm.disabled=false;
     startFilm.hidden=false;
     startFilm.querySelector('span').hidden=false;
     startFilm.querySelector('.loading').hidden=true;
   }
 });

 // Match the in-app Calendar tile using the visitor’s local date.
 const today=new Date();
 get('[data-weekday]').textContent=today.toLocaleDateString('en-US',{weekday:'short'}).toUpperCase();
 get('[data-day]').textContent=today.getDate();
 const layers=get('.layers');
 const buttons=[...layers.querySelectorAll('.level')];
 const popup=button=>document.getElementById(button.getAttribute('aria-controls'));
 let active=null,keyboard=false,press=false,hideTimer,enterTimer,frame=0,restoring=false;
 function position(){
   if(!active)return;
   const panel=popup(active);
   const rect=active.getBoundingClientRect();
   const viewport=window.visualViewport;
   const left=viewport?.offsetLeft||0, top=viewport?.offsetTop||0;
   const right=left+(viewport?.width||document.documentElement.clientWidth);
   const bottom=top+(viewport?.height||innerHeight);
   const edge=Math.max(top,header.getBoundingClientRect().bottom);
   if(rect.bottom<=edge||rect.top>=bottom){hide();return}
   const w=panel.offsetWidth;
   const h=panel.firstElementChild.scrollHeight+2;
   const x=rect.left+rect.width/2;
   const clamp=(n,a,b)=>Math.max(a,Math.min(n,b));
   const start=clamp(x-w/2,left+14,right-w-14);
   const stack=innerWidth<=700;
   const group=stack?layers.getBoundingClientRect():rect;
   const up=group.top-edge-20;
   const down=bottom-group.bottom-20;
   const below=up<h&&down>up;
   const room=Math.max(86,below?down:up);
   const y=below?group.bottom+10:group.top-Math.min(room,h)-10;
   panel.classList.toggle('below',below);
   panel.style.setProperty('--room',Math.floor(room-2)+'px');
   panel.style.setProperty('--arrow',clamp(x-start,20,w-20)+'px');
   panel.style.left=Math.round(start)+'px';
   panel.style.top=Math.round(y)+'px';
 }
 function reposition(){
   if(!active||frame)return;
   frame=requestAnimationFrame(()=>{frame=0;position()});
 }
 function hide(restore=false){
   clearTimeout(enterTimer);clearTimeout(hideTimer);
   if(!active)return;
   const previous=active;
   active=null;
   popup(previous).hidden=true;
   previous.setAttribute('aria-expanded','false');
   keyboard=false;press=false;
   if(restore){
     restoring=true;
     previous.focus({preventScroll:true});
     restoring=false;
   }
 }
 function show(button,viaKeyboard=false){
   clearTimeout(enterTimer);clearTimeout(hideTimer);
   if(button!==active){
     hide();
     active=button;
     button.setAttribute('aria-expanded','true');
     popup(button).hidden=false;
     position();
   }
   keyboard=viaKeyboard;
 }
 for(const button of buttons){
   const holder=button.parentElement;
   const panel=popup(button);
   button.addEventListener('pointerenter',e=>{
     if(e.pointerType!=='mouse')return;
     clearTimeout(hideTimer);clearTimeout(enterTimer);
     if(active!==button)enterTimer=setTimeout(()=>show(button),active?48:95);
   });
   panel.addEventListener('pointerenter',()=>{clearTimeout(hideTimer);clearTimeout(enterTimer)});
   holder.addEventListener('pointerleave',e=>{
     if(e.pointerType!=='mouse')return;
     clearTimeout(enterTimer);
     if(!keyboard)hideTimer=setTimeout(()=>hide(),165);
   });
   button.addEventListener('focus',()=>{
     if(restoring||!button.matches(':focus-visible'))return;
     const r=button.getBoundingClientRect();
     if(r.top<header.getBoundingClientRect().bottom||r.bottom>innerHeight)
        button.scrollIntoView({block:'center',behavior:'instant'});
     show(button,true);
   });
   button.addEventListener('click',e=>{
     if(active===button&&(press||e.detail===0)){hide();return}
     show(button,e.detail===0);
     press=true;
   });
 }
 layers.addEventListener('keydown',e=>{
   if(!e.target.matches('.level'))return;
   const n=buttons.indexOf(e.target);
   const target={ArrowLeft:(n+buttons.length-1)%buttons.length,ArrowRight:(n+1)%buttons.length,Home:0,End:buttons.length-1}[e.key];
   if(target!==undefined){e.preventDefault();buttons[target].focus();show(buttons[target],true)}
   if(e.key==='ArrowDown'||e.key==='ArrowUp'){
      e.preventDefault();show(buttons[n],true);
   }
 });
 document.addEventListener('keydown',e=>{
   if(e.key==='Escape'&&active){e.preventDefault();hide(layers.contains(document.activeElement))}
 });
 document.addEventListener('pointerdown',e=>{if(!layers.contains(e.target))hide()});
 document.addEventListener('focusin',e=>{if(active&&!active.parentElement.contains(e.target))hide()});
 addEventListener('blur',()=>hide());
 addEventListener('scroll',reposition,{passive:true});
 addEventListener('resize',reposition);
 window.visualViewport?.addEventListener('resize',reposition);
 window.visualViewport?.addEventListener('scroll',reposition);

 const carousel = get('.carousel');
 const pages = get('.pages');
 const cards = [...pages.children];
 const reduced = matchMedia('(prefers-reduced-motion: reduce)');
 const control = get('.rotate');
 const count = get('.count');
 const output = get('.announcement');
 let index = 0, timer, visible=false, hovering=false, paused=reduced.matches, gesture=null;
 function schedule(){
   clearTimeout(timer);
   if (visible && !document.hidden && !paused && !hovering && !gesture)
     timer=setTimeout(()=>turn(1,false),8000);
 }
 function setPaused(value){
   paused=value;
   const label=paused?'Play stories':'Pause stories';
   control.setAttribute('aria-label',label);
   control.title=label;
   control.classList.toggle('stopped',paused);
   schedule();
 }
 function turn(delta,manual=true){
   const length=cards.length, half=Math.floor(length/2);
   index=(index+delta+length)%length;
   cards.forEach((card,i)=>{
     card.dataset.at=(i-index+length+half)%length-half;
     card.setAttribute('aria-hidden',String(index!==i));
   });
   count.textContent=(index+1)+' / '+length;
   if(manual){
     const active=cards[index];
     output.textContent='Story '+(index+1)+' of '+length+'. '+active.querySelector('.by b').textContent+
        ', fictional testimonial. '+active.querySelector('blockquote').textContent;
     setPaused(true);
   }else schedule();
 }
 get('.prev').addEventListener('click',()=>turn(-1));
 get('.next').addEventListener('click',()=>turn(1));
 control.addEventListener('click',()=>setPaused(!paused));
 carousel.addEventListener('keydown',e=>{
   if(e.key==='ArrowLeft'||e.key==='ArrowRight'){
      e.preventDefault();
      turn(e.key==='ArrowLeft'?-1:1);
   }
 });
 carousel.addEventListener('focusin',e=>{
   if(e.target.matches(':focus-visible')&&!carousel.contains(e.relatedTarget))setPaused(true);
 });
 pages.addEventListener('pointerenter',e=>{if(e.pointerType==='mouse'){hovering=true;schedule()}});
 pages.addEventListener('pointerleave',()=>{hovering=false;schedule()});
 pages.addEventListener('dragstart',e=>e.preventDefault());
 pages.addEventListener('pointerdown',e=>{
   if(e.isPrimary && e.button===0){
     gesture={x:e.clientX,y:e.clientY,id:e.pointerId};
     pages.setPointerCapture(e.pointerId);
     schedule();
   }
 });
 pages.addEventListener('pointerup',e=>{
   if(!gesture || e.pointerId!==gesture.id)return;
   const x=e.clientX-gesture.x,y=e.clientY-gesture.y;
   gesture=null;
   if(Math.abs(x)>35 && Math.abs(x)>Math.abs(y)*1.4)turn(x<0?1:-1);
   else schedule();
 });
 pages.addEventListener('pointercancel',()=>{gesture=null;schedule()});
 reduced.addEventListener('change',()=>{if(reduced.matches)setPaused(true)});
 document.addEventListener('visibilitychange',schedule);
 setPaused(paused);
 new IntersectionObserver(([entry])=>{
   visible=entry.intersectionRatio>=0.4;
   schedule();
 },{threshold:[0,.4]}).observe(carousel);
})();
