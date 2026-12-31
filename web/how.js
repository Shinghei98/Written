(() => {
 const get = selector => document.querySelector(selector);
 const motion=matchMedia('(prefers-reduced-motion: reduce)');
 if('IntersectionObserver' in window && !motion.matches){
   const observer=new IntersectionObserver(entries=>{
     for (const entry of entries) if(entry.isIntersecting){
        entry.target.classList.add('is-written');
        observer.unobserve(entry.target);
     }
   },{threshold:0.08});
   for(const node of [get('.trail'),get('.methods')]){
     node.classList.add('draw');observer.observe(node);
   }
 }
 // Each leaf keeps its original physical page number, including both covers.
 const book=get('.book'), library=get('.library'), source=get('.book-pages');
 const original=[...source.children], total=original.length;
 const single=matchMedia('(max-width:767px), (max-width:880px) and (orientation:portrait)');
 const reader=get('.reader'), frame=get('.book-window'), binding=get('.binding');
 const directory=get('.directory'), thumbs=get('.miniatures'), expand=get('.expand');
 const all=selector=>[...reader.querySelectorAll(selector)];
 let current=1, zoom=1, flip=null, openedGrid=false, lastWidth=0;
 const limit=n=>Math.min(total,Math.max(1,n));
 const first=n=>single.matches||n===1?n:2*Math.floor(n/2);
 const shown=n=>first(n)===1||single.matches?[first(n)]:[first(n),first(n)+1].filter(i=>i<=total);
 const hashPage=()=>Number((location.hash.match(/^#book-(\d+)$/)||[])[1])||1;
 const label=n=>original[n-1].querySelector('h2')?.textContent||original[n-1].querySelector('.pg-kicker')?.textContent||(n===1?'Front cover':'Back cover');
 function jumpTo(n){
   current=limit(n);draw();updateAddress();
   frame.focus({preventScroll:true});
 }
 function leaf(n,small=false){
   const item=original[n-1], el=document.createElement('div');
   el.className='folio'+(n===1?' cover':n===total?' back':'');el.dataset.page=n;
   const text=document.createElement('div');text.className='leaf-text';
   text.innerHTML=item.innerHTML;
   if(!small){
     el.setAttribute('role','group');
     el.setAttribute('aria-label','Page '+n+'. '+label(n));
     for (const row of text.querySelectorAll('.pg-toc li')){
       const dest=Number(row.querySelector('b').textContent);
       const link=document.createElement('button');
       link.type='button';link.append(...row.childNodes);
       link.addEventListener('click',()=>jumpTo(dest));row.append(link);
     }
   }
   el.append(text);return el;
 }
 function stopFlip(){
   if(!flip)return;
   flip.getAnimations().forEach(a=>a.cancel());
   flip.remove();flip=null;
 }
 function fit(){
   const room=frame.clientWidth;
   const gutter=single.matches?Math.min(38,room*.098):Math.max(144,room*.145);
   const natural=(room-gutter)/(single.matches?1:2);
   const dimensions=getComputedStyle(frame);
   const maxH=parseFloat(dimensions.maxHeight)-parseFloat(dimensions.paddingTop)-parseFloat(dimensions.paddingBottom);
   const high=Math.max(single.matches?285:310,(maxH-2)/1.4);
   const size=Math.floor(Math.min(natural,high,library.classList.contains('enlarged')?730:480)*zoom);
   binding.style.setProperty('--leaf',size+'px');
   for (const txt of all('.binding>.folio:not(.cover,.back) .leaf-text')){
     // Fit the densest chapters without hiding any overflow at larger text settings.
     let scale=3.85;
     txt.style.fontSize=scale+'cqw';
     while(txt.scrollHeight>txt.clientHeight+1 && scale>2.55){
       scale-=.05;txt.style.fontSize=scale.toFixed(3)+'cqw';
     }
   }
   frame.scrollLeft=(frame.scrollWidth-frame.clientWidth)/2;
   frame.scrollTop=0;
 }
 function draw(direction=0){
   stopFlip();
   const visible=shown(current);
   const old=[...binding.children];
   const previous=direction===1?old.at(-1):old[0];
   binding.classList.toggle('two',visible.length===2);
   binding.replaceChildren(...visible.map(n=>leaf(n)));
   get('.counter').textContent=visible.join('–')+' / '+total;
   all('.previous').forEach(button=>button.disabled=visible[0]===1);
   all('.next').forEach(button=>button.disabled=visible.at(-1)===total);
   fit();
   if(direction&&previous&&!motion.matches&&zoom===1&&previous.animate){
     const toLeft=direction===1;
     flip=previous;flip.inert=true;
     flip.setAttribute('aria-hidden','true');
     Object.assign(flip.style,{position:'absolute',top:0,zIndex:3,backfaceVisibility:'hidden',
       [toLeft?'right':'left']:0,transformOrigin:toLeft?'left center':'right center'});
     binding.append(flip);
     const anim=flip.animate([{transform:'rotateY(0deg)'},{transform:'rotateY('+(toLeft?-106:106)+'deg)'}],
       {duration:380,easing:'cubic-bezier(.35,.04,.18,.96)',fill:'forwards'});
     anim.onfinish=()=>{if(anim.effect.target===flip)stopFlip()};
   }
 }
 function updateAddress(){
   const fragment=current===1?'#book':'#book-'+current;
   try{history.replaceState(null,'',fragment)}catch{}
 }
 function turn(dir){
   const pos=shown(current);
   const next=dir>0?pos.at(-1)+1:pos[0]-1;
   if(next<1||next>total)return;
   current=next;
   const hadFocus=reader.contains(document.activeElement);
   draw(dir);updateAddress();
   if(hadFocus&&!reader.contains(document.activeElement))frame.focus({preventScroll:true});
 }
 function magnify(value){
   stopFlip();zoom=Math.max(1,Math.min(2.5,value));
   get('.zoom-display').textContent=Math.round(zoom*100)+'%';
   get('.smaller').disabled=zoom===1;get('.bigger').disabled=zoom===2.5;
   frame.classList.toggle('zoomed',zoom>1);
   fit();
 }
 function openGrid(){
   if(!openedGrid){
     original.forEach((_,i)=>{
       const n=i+1, thumb=document.createElement('button');
       thumb.type='button';thumb.setAttribute('aria-label','Page '+n+'. '+label(n));
       thumb.innerHTML='<span class="thumb" aria-hidden="true" inert></span><span class="thumb-label"><b>'+n+'</b><span></span></span>';
       thumb.querySelector('.thumb-label span').textContent=label(n);
       const preview=leaf(n,true);
       for(const link of preview.querySelectorAll('a'))link.replaceWith(link.textContent);
       thumb.querySelector('.thumb').append(preview);
       thumb.addEventListener('click',()=>{directory.close();jumpTo(n)});
       thumbs.append(thumb);
     });
     openedGrid=true;
   }
   for(const btn of thumbs.children)btn.removeAttribute('aria-current');
   const target=thumbs.children[current-1];target.setAttribute('aria-current','page');
   directory.showModal();
   target.focus({preventScroll:true});target.scrollIntoView({block:'center',behavior:'instant'});
 }
 function enlarged(on){
    library.classList.toggle('enlarged',on);
    const title=on?'Exit full screen':'Full screen';
    expand.title=title;expand.setAttribute('aria-label',title);
    expand.setAttribute('aria-pressed',String(on));
    for(const node of document.querySelectorAll('body>.notice,body>header,main>section:not(#book),footer'))node.inert=on;
    requestAnimationFrame(()=>{
       fit();
       if(!on)book.scrollIntoView({block:'nearest',behavior:'instant'});
    });
 }
 const nativeScreen=()=>document.fullscreenElement||document.webkitFullscreenElement;
 function closeScreen(){
   if(nativeScreen())(document.exitFullscreen||document.webkitExitFullscreen)?.call(document);
   else enlarged(false);
 }
 expand.addEventListener('click',async()=>{
    if(library.classList.contains('enlarged')){closeScreen();return}
    enlarged(true);
    try{await (library.requestFullscreen||library.webkitRequestFullscreen)?.call(library)}catch{}
 });
 for(const event of ['fullscreenchange','webkitfullscreenchange'])
   document.addEventListener(event,()=>enlarged(nativeScreen()===library));
 get('.overview').addEventListener('click',openGrid);
 get('.shut').addEventListener('click',()=>directory.close());
 directory.addEventListener('click',e=>{if(e.target===directory)directory.close()});
 for(const dir of [-1,1])all(dir===1?'.next':'.previous').forEach(b=>b.addEventListener('click',()=>turn(dir)));
 get('.smaller').addEventListener('click',()=>magnify(zoom-.25));
 get('.bigger').addEventListener('click',()=>magnify(zoom+.25));
 get('.zoom-display').addEventListener('click',()=>magnify(1));
 document.addEventListener('keydown',e=>{
    if(directory.open||e.metaKey||e.ctrlKey||e.altKey)return;
    if(e.key==='Escape'&&library.classList.contains('enlarged')){closeScreen();return}
    if(!reader.contains(document.activeElement))return;
    if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();turn(e.key==='ArrowRight'?1:-1)}
    if(e.key==='Home'||e.key==='End'){e.preventDefault();jumpTo(e.key==='Home'?1:total)}
 });
 let swipe=null,suppressClick=0;
 frame.addEventListener('touchstart',e=>{
   swipe=zoom===1&&e.touches.length===1?e.touches[0]:null;
 },{passive:true});
 frame.addEventListener('touchcancel',()=>swipe=null);
 frame.addEventListener('touchend',e=>{
    if(!swipe)return;
    const x=e.changedTouches[0].clientX-swipe.clientX,y=e.changedTouches[0].clientY-swipe.clientY;
    swipe=null;
    if(Math.abs(x)>40&&Math.abs(x)>Math.abs(y)*1.3){suppressClick=Date.now()+400;turn(x<0?1:-1)}
 },{passive:true});
 binding.addEventListener('click',e=>{
    if(zoom>1||e.target.closest('button,a')||String(window.getSelection()).trim()||Date.now()<suppressClick)return;
    const el=e.target.closest('.folio');
    if(!el)return;
    const rect=binding.getBoundingClientRect();
    turn(el.classList.contains('cover')?1:el.classList.contains('back')?-1:e.clientX-rect.left<rect.width/2?-1:1);
 });
 const adjust=()=>{if(innerWidth!==lastWidth){lastWidth=innerWidth;draw()}else fit()};
 function followHash(){
    if(!/^#book(-\d+)?$/.test(location.hash))return;
    current=limit(hashPage());draw();
    book.scrollIntoView({behavior:'instant',block:'start'});
 }
 library.hidden=false;source.hidden=true;
 current=limit(hashPage());lastWidth=innerWidth;
 draw();magnify(1);
 single.addEventListener('change',()=>draw());
 addEventListener('resize',adjust);
 addEventListener('hashchange',followHash);
 document.fonts.ready.then(()=>{fit();followHash()});
})();
