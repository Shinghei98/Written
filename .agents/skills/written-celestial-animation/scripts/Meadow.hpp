#pragma once
// The Blush rose shares the bed's coordinates, lighting and occlusion.
namespace meadow {
struct Screen {P p; float scale;};
struct View {
    float x,y,d,cs,sn,f;
    P turn;
    View(const Camera& cam) {
        float t=cam.now, rise=Camera::retreat(t), drift=e(t,4.89,6.36);
        float groundPitch=-.203f-.159f*rise;
        f=cam.f;turn=cam.cs;
        float lens=416-85*rise+5*drift;
        d=1.36f+2.99f*rise+.35f*drift;
        x=.023f+.147f*e(t,.0f,3.0f)-.37f*e(t,2.87f,6.54f);
        float anchor=544+64*rise+8*drift;
        y=.61f+d*tanf(atanf((anchor-478)/lens)-groundPitch);
        cs=cosf(cam.pitch);sn=sinf(cam.pitch);
    }
    Screen project(float worldX,float worldZ,float height) const {
        float z=worldZ+d, h=y-height, denom=cs*z-sn*h;
        float s=f/max(.06f,denom);
        return {ctr+rot(P{worldX-x,z*sn+h*cs}*s,turn),s};
    }
};

// Pre-filter the Swift watercolor plates in premultiplied color. The field
// contains enough flowers to resolve individual petals only in the near rows.
struct Plate {
    static constexpr int side=1024;
    array<Img,9> levels,daylight;

    void build(const Img& src, P center, float extent, bool leaf) {
        Img& base=levels[0];
        base.alloc(side,side); daylight[0].alloc(side,side);
        for(int j=0;j<side;j++)for(int i=0;i<side;i++){
            float u=(i+.5f)/side-.5f,v=(j+.5f)/side-.5f;
            auto pt=center+P{u,v}*extent;
            float scale=src.w/440.f;
            C col=src.sample(pt.x*scale-.5f,pt.y*scale-.5f);
            if(leaf){
                col*=e(pt.x,202,195)*e(pt.y,644,639)*e(pt.x,82,85)*e(pt.y,581,585);
                // Omit the thin stem at the inner end of the leaflet.
                if(pt.x>197 && pt.y<629)col=0;
            }

            if(!leaf&&pt.y>645)col*=e(pt.y,713,645);
            float a=col.a;
            if(a<.00001f)continue;
            C c=col/a;
            // Store the observed wash, watercolor value and leaf contribution.
            float green=leaf?1:sat((c.g-c.b)*8)*e(pt.y,521,567);
            green=max(green,e(pt.y,565,572));
            float ink=sat((c.g-.39f)*1.68f);
            float value=mix(.3f+.69f*ink,.48f+.44f*ink,green);
            float upper=sat(.53f-v*1.5f);
            float l=value*(.5f+.60f*upper);
            if(leaf)l=(.32f+.77f*sat((c.g-.53f)*2.3f))*(.76f-.81f*v);
            base.data[j*side+i]=C{(1-green)*l,green*l,(1-green)*ink*ink*upper,1.f}*a;
            C dayLeaf=c*C{.64f,.85f,.84f,0}*(.57f+.43f*upper);
            C dayPetal=c*mix(C{.78f,.68f,.78f,0},C{1.012f,1.004f,.991f,0},smooth(.24f+upper));
            daylight[0].data[j*side+i]=mix(dayPetal,dayLeaf,green)*a;
        }
        for(auto layers:{&levels,&daylight}){
            for(int k=1;k<9;k++){
                auto& from=(*layers)[k-1];
                auto& to=(*layers)[k];
                to.alloc(from.w/2,from.h/2);
                for(int j=0;j<to.h;j++)for(int i=0;i<to.w;i++){
                    auto a=&from.data[2*(j*from.w+i)];
                    to.data[j*to.w+i]=(a[0]+a[1]+a[from.w]+a[from.w+1])*.25f;
                }
            }
        }
    }
    // A textured quad in the focal plane of this bloom.
    void draw(Film& film,P p,P cs,float w,float h,C tint,C green,C highlight,C fog,float alpha,float coc,C dayTint,C dayFog,float daylightWeight) const {
        if(alpha<=.001f||abs(w)<.06f||h<.06f)return;
        float s=film.s;
        float dx=.5f*s*(abs(cs.x*w)+abs(cs.y*h));
        float dy=.5f*s*(abs(cs.y*w)+abs(cs.x*h));
        p=p*s-.5f;
        int x0=max(0,int(p.x-dx)),x1=min(film.w-1,int(p.x+dx+1));
        int y0=max(0,int(p.y-dy)),y1=min(film.h-1,int(p.y+dy+1));
        if(x0>x1||y0>y1)return;
        float m=clamp(log2f(float(side)*(1+coc*s)/(s*min(abs(w),h))),0.f,7.99f);
        int k=int(m);float r=m-k;
        const auto& a=levels[k];
        const auto& b=levels[k+1];
        float fw=a.w/(w*s),fh=a.h/(h*s);
        P delta={fw*cs.x,-fh*cs.y},step={fw*cs.y,fh*cs.x};
        P first=delta*(x0-p.x)+step*(y0-p.y)+a.w*.5f;
        for(int y=y0;y<=y1;y++){
            P q=first+step*float(y-y0);
            auto dst=&film.buf[y*film.w];
            for(int x=x0;x<=x1;x++,q+=delta){
                if(q.x<0||q.y<0||q.x>=a.w||q.y>=a.h)continue;
                auto v=mix(a.sample(q.x-.5f,q.y-.5f),b.sample(q.x*.5f-.5f,q.y*.5f-.5f),r);
                if(v.a<.0003f)continue;
                auto color=tint*v.r+green*v.g+highlight*v.b+fog*v.a;
                if(daylightWeight>.00001f){
                    C ink=mix(daylight[k].sample(q.x-.5f,q.y-.5f),
                              daylight[k+1].sample(q.x*.5f-.5f,q.y*.5f-.5f),r);
                    color=mix(color,ink*dayTint+dayFog*v.a,daylightWeight);
                }
                dst[x]+=(color-dst[x]*v.a)*alpha;
            }
        }
    }
};
Plate petals[4],leaf;
struct Plant {
    float x,z,height,size,tilt,lean,warmth,variation,phase;
    int stage;
    float light;
};
vector<Plant> plants;
void seed(){
    Img asset;
    const char* names[]={"bud.png","cup.png","opening.png"};
    for(int i=0;i<4;i++){
        if(i<3)asset.load(names[i]);
        petals[i].build(i<3?asset:rose,P{215,484},512,false);
    }
    leaf.build(rose,P{142,612},140,true);
    // Jitter the planting and use different wavelengths for the swells of
    // foliage and patches of flowers. Distance fog hides the far sampling limit.
    for(int row=-9;row<236;row++){
        float z0=.574f*row;
        int n=ceilf((max(0.f,z0)*1.15f+9)/.632f);
        for(int i=-n;i<=n;i++){
            float z=z0+rnd(-.249,.249);
            float x=(i+.52f*(row&1))*.632f+rnd(-.26,.26);
            if(hypotf(x,z)<.83f)continue;
            float swale=.31f*sinf(.76f*x+.55f*z+1.21f)+.25f*sinf(1.27f*x-.45f*z+1)
                       +.54f*sinf(x*.28f+z*.412f+.7f)+.25f*sinf(x*.233f-z*.597f);
            float patch=hnoise(.45f*x+11.2f,.55f*z-15.1f);
            float depth=e(z,1,15);
            float hill=swale*(.13f+.27f*depth)+depth*.56f*sinf(x*.13f-z*.18f);
            float height=.32f+hill+.22f*patch+rnd(-.19,.21);
            float size=rnd(.414f,.767f)*(.9f+.22f*patch);
            float type=rnd();
            int stage=type<.09f?0:type<.33f?1:type<.58f?2:3;
            if(z<0)height-=.23f*e(-z,0,1.5f);
            float light=(.7f+.35f*patch)*rnd(.68f,1.14f);
            if(rnd()<.17f)stage=-1;
            plants.push_back({x,z,height,size,rnd(-.65f,.65f),rnd(-.55f,.55f),rnd(),rnd(),rnd(0,tau),stage,light});
        }
    }
    // Dense lower branches and new growth fill in beneath the flower heads.
    for(int row=-13;row<=30;row++) for(int k=-21;k<=21;k++) {
        float z=.383f*row+rnd(-.166f,.166f);
        float x=.419f*(k+.52f*(row&1))+rnd(-.16f,.16f);
        float y=.16f*sinf(1.25f*z+.86f*x)+.148f*sinf(x*2.96f-.73f*z);
        int stage=-1;
        float size=rnd(.38f,.68f);
        float height=y+rnd(-.21f,.06f);
        float distance=hypotf(x,z);
        float q=rnd();
        if(q>.42f && distance>.62f){
            stage=q<.655f?0:q<.838f?1:q<.902f?2:3;
            size*=rnd(.73f,1.09f);
            height+=rnd(.04f,.2f);
        }
        if(distance<.93f)height-=.13f;
        plants.push_back({x,z,height,size,rnd(-1.15f,1.15f),rnd(-.44f,.44f),rnd(),rnd(),rnd(0,tau),stage,rnd(.56f,.91f)});
    }
    // Hand-place the first cluster in the same world space as the distant beds.
    // All stems use the same renderer and are sorted together, far to near.
    plants.erase(remove_if(plants.begin(),plants.end(),[](const Plant& p){
        return p.z>-.95f&&p.z<1.20f&&abs(p.x)<1.07f&&p.height>.17f;
    }),plants.end());
    const Plant cluster[]={
        // x, z, height, size, tilt, lean, warmth, shape, phase, bloom, light
        {-.08f,1.01f,.823f,.68f,-.57f,-.23f,.40f,.5f,1.44f,1,.83f},
        {.59f,.95f,.83f,.797f,.24f,.18f,.68f,.32f,4.27f,3,.95f},
        {-.85f,.84f,.74f,.89f,-.51f,.20f,.90f,.57f,5.09f,2,.91f},
        {-.404f,.54f,.74f,.556f,.77f,.30f,.63f,.56f,3.49f,2,.89f},
        {.378f,.46f,.69f,.63f,-.53f,.17f,.4f,.55f,4.19f,0,.95f},
        {.764f,.301f,.46f,.83f,.65f,-.25f,.66f,.55f,.81f,1,.95f},
        {-.664f,.18f,.438f,.78f,-.61f,-.44f,.48f,.29f,4.79f,3,.96f},
        {0.f,0.f,.61f,.774f,-.04f,.06f,.847f,.70f,2.15f,3,.975f},
        {.633f,-.14f,.414f,.733f,.50f,-.17f,.57f,.80f,4.68f,2,.94f},
        {-.42f,-.36f,.303f,.65f,-.63f,-.13f,.665f,.71f,3.58f,1,.91f},
        {.286f,-.54f,.348f,.603f,.58f,.21f,.39f,.52f,1.01f,3,.945f},
        {-.12f,-.664f,.168f,.532f,-.5f,.29f,.74f,.7f,4.83f,2,.92f},
        {.715f,-.82f,.258f,.58f,.3f,-.22f,.94f,.25f,.22f,1,.88f}
    };
    plants.insert(plants.end(),begin(cluster),end(cluster));

    sort(plants.begin(),plants.end(),[](auto& a,auto& b){return a.z>b.z;});
}


// A thin rose-colored haze catches the moonlight where the canopy meets the sky.
inline float moonPath(float x,float z){
    float lane=(x-.216f*(z+4.6f))/(1.18f+.17f*max(0.f,z));
    return 1.f/(1.f+lane*lane);
}
constexpr C periwinkle={.45f,.42f,.69f,0},peach={1.f,.66f,.57f,0};
void horizon(Film& film,Camera cam,float show){
    dispatch_apply(film.h,queue,^(size_t iy){
        for(int i=0;i<film.w;i++){
            P uv=P{i+.5f,iy+.5f}/film.s;
            P angle=cam.direction(uv);
            if(angle.y>.45f)continue;
            float u=angle.x;
            float y=angle.y;
            float slope=.011f*sinf(7.1f*u-1.8f)+.007f*sinf(u*24+1.5f)+.004f*(hnoise(u*55+1.5f,2.7)-.5f);
            float fog=y-slope;
            float axis=1/(1+sq((u-.214f)*3.86f));
            float cloud=.62f*hnoise(u*6+23,y*26+.06f*cam.now)+.38f*hnoise(18*u-24,y*95);
            C rim=mix(C{.32,.29,.526,0},C{.91,.57,.67,0},.32f+axis*.54f);
            float haze=e(y,.45f,.21f)/(1+sq((fog+.03f)*7.6f));
            auto& px=film.buf[iy*film.w+i];
            C col=px*(1-.6f*haze)+rim*(haze*(.48f+.37f*cloud));
            col+=peach*(axis*.153f*sq(sat(1-abs(y)/.31f)));
            float ground=e(fog,.005f,-.026f);
            C soil=mix(C{.015,.048,.079,0},C{.067,.111,.169,0},.25f+.44f*cloud+axis*.29f);
            soil+=C{.013,.020,.031,0}*hnoise(47*u-24,134*y-1);
            C land=mix(soil,rim*(.68f+cloud*.22f),.84f*sq(sat(1+fog*3.21f)));
            col=mix(col,land,ground);
            float dusk=e(cam.now,.23f,2.22f);
            C dayHorizon=mix(C{.88f,.735f,.674f,0},C{.98f,.818f,.696f,0},cloud);
            C daySoil=mix(C{.235f,.35f,.32f,0},dayHorizon,.75f*sq(sat(1+fog*3.9f)));
            C bright=mix(mix(px,dayHorizon,haze*.48f),daySoil,ground);
            px=mix(px,mix(bright,col,dusk),show);

        }
    });
}

void paint(Film& film,Camera cam) {
    float t=cam.now;
    if(t>8.09f)return;
    View lens(cam);
    float focus=e(t,1.67f,4.48f);
    float awake=e(t,1.05f,2.84f);
    float day=1-e(t,.12f,2.16f);
    float glimmer=e(t,.92f,2.63f);
    horizon(film,cam,1.f-e(t,7.82f,8.08f));
    // Each plant has its own fixed location in the garden. Project that location
    // again for every frame. Small foreground movements have the most parallax.
    for(const Plant& a:plants){
        float z=a.z, x=a.x;
        if(z+lens.d<.03f)continue;
        float wind=.019f*sinf(t*1.93f+x*.85f+z*.7f)+.012f*sinf(a.phase+t*1.32f);
        Screen screen=lens.project(x+wind,z,a.height);
        auto p=screen.p;
        float size=screen.scale*a.size;
        float border=1.34f*size+7;
        if(p.x< -border||p.x>440+border||p.y< -border||p.y>956+border)continue;
        float d=sqrtf(sq(x-lens.x)+sq(z+lens.d)+sq(lens.y-a.height));
        float depth=1-expf(-.037f*max(0.f,d-4.8f));
        float density=e(d,127,65);
        float alpha=density;
        if(alpha<.0002f)continue;
        float lane=moonPath(x,z);
        float light=a.light;
        float v=a.variation;
        float phase=a.phase;
        float mist=depth*(.76f+.17f*depth);
        float path=lane*(.6f+.4f*e(z,0,12));
        float sweep=pulse(t-.089f*max(0.f,z)-.122f*fabsf(x),3.31f,4.14f,4.41f,5.30f);
        float moon=.78f+.23f*path+.081f*sinf(.76f*x-.96f*z+1.6f*t)+.20f*sweep;
        float fill=pulse(t,1.37f,2.85f,3.30f,4.9f)*e(abs(z),5.3f,.1f);
        float energy=light*moon*(.80f+.20f*awake)*(1.09f-.063f*depth)+.09f*fill;

        float distanceLight=energy*(1-mist);
        C fog=mix(C{.237,.265,.465,0},C{.55,.36,.58,0},depth)*(mist*(.79f+.47f*path));
        fog+=peach*(sq(depth)*lane*.104f);
        C hue=mix(C{.761,.32,.595,0},C{.963,.604,.798,0},a.warmth);
        if(v>.8f)hue=mix(hue,C{.996,.689,.697,0},.67f);
        if(v<.19f)hue=mix(hue,C{.64,.535,.91,0},.57f);
        C blossom=hue*distanceLight;
        C shine=mix(ice,cream,.4f+.54f*a.warmth)*((.238f+.105f*lane+.27f*fill)*distanceLight);
        C green=mix(C{.11,.278,.328,0},C{.29,.57,.555,0},v)*distanceLight;
        float blur=abs(z)*.63f;
        float coc=(1-focus)*min(3.1f,blur*1.53f)+.19f*depth;
        if(z<0)coc+=e(-z,.3f,2.8f)*1.61f;
        float dayMist=1-expf(-max(0.f,d-1.5f)*.094f);
        C dayTint=mix(C{.969f,.861f,.93f,0},C{1.018f,1.005f,.982f,0},a.warmth);
        dayTint*=clamp(.71f+.33f*light,.85f,1.04f)*(1-dayMist);
        C dayFog=mix(C{.988f,.749f,.741f,0},C{1,.867f,.773f,0},dayMist)*dayMist;
        float angle=cam.roll+a.tilt*.65f+wind*1.2f;
        P east=vec(cam.roll),down={-east.y,east.x};
        float flip=a.phase>pi?-1:1;
        if(size>1.9f){
            int count=2+(size>9)+(size>16)+(a.stage<0?2:0);
            float leafGain=.57f+.31f*light;
            for(int j=0;j<count;j++){
                float side=(j%2?1.f:-1.f);
                float len=size*(.873f+.25f*sinf(phase*12.66f+j*4.27f));
                float tilt=cam.roll-side*(.11f+.87f*sinf(phase*.81f+j*2.17f))+wind*1.5f;
                P lp=p+east*(size*(side*(.26f+.16f*cosf(.92f*phase+j*1.05f))+a.lean*.26f))
                    +down*size*((a.stage<0?-.07f:.41f)+j*.108f+.16f*cosf(phase+2.5f*j));
                float intensity=leafGain*(.75f+.246f*sinf(phase*3.45f+2.4f*j));
                float vis=e(size,1.9f,3.6f);
                int extra=j-(a.stage<0?4:2);
                if(extra==1)vis*=e(size,16,22);
                if(extra==0)vis*=e(size,9,14);
                leaf.draw(film,lp,vec(tilt),-side*len,len*(.85f+.33f*v),C{},green*intensity,C{},fog,alpha*vis,coc,dayTint*(.73f+intensity*.29f),dayFog,day);

            }
        }
        if(a.stage<0)continue;
        float tall=1.6f*size*(.77f+.36f*v);
        float wide=size*(1.62f+.24f*sinf(phase+1.3f));
        P rotator=vec(angle);
        P shift=rot(P{0,tall*.111f},rotator);
        if(a.stage==0)shift*=.125f;
        if(a.stage==1)shift*=.64f;
        float flicker=powf(sat(.5f+.5f*sinf(t*2.2f+phase*18)),8.f);
        float glow=alpha*(1-mist)*energy*glimmer;
        if(size>3.8f)film.glow(p,size*1.29f,hue,glow*(.142f+.18f*flicker+.11f*fill));
        petals[a.stage].draw(film,p+shift,rotator,flip*wide,tall,blossom,green,shine,fog,alpha,coc,dayTint,dayFog,day);
        if(v>.34f && size>2.1f){
            P spec=p+rot(P{size*(.21f*cosf(phase*13)),size*(-.31f+.18f*sinf(phase*6))},rotator);
            float glint=sq(flicker)*glow;
            if(size>36.f && glimmer>0) {
                // Small starlight reflections across the entire bed.
                for(int m=0;m<4;m++){
                    float phaseOffset=phase*7.2f+2.12f*m;
                    float twinkle=powf(sat(.5f+.5f*sinf(t*3.72f+phaseOffset)),6);
                    P point=p+rot(P{size*.345f*sinf(phaseOffset*4.6f),
                                    size*(-.175f+.165f*cosf(phaseOffset*1.6f))},rotator);
                    float power=glow*twinkle*e(size,36,85)*.93f;
                    film.flare(point,clamp(size*.0075f,.8f,1.65f),cream,power,power*11,cam.cs);
                }
            }

            film.flare(spec,clamp(size*.048f,.58f,1.56f),cream,glint*1.63f,13*glint,cam.cs);
        }
    }
}
// The first few glints rise from the blooms with the camera. Keep them in
// world space so that they naturally move past the rim of the field.
void pollen(Film& film, Camera camera) {
    float t=camera.now;
    if(t<3.58f||t>7.76f)return;
    View lens(camera);
    for(int i=200;i<455;i++) {
        auto p=dust[i];
        float age=t-3.58f-p.d*2.48f;
        if(age<=0||age>2.77f)continue;
        float z=p.w*11.6f-1.73f;
        float x=(p.uv.x-.5f)*(z+5.4f)*1.32f;
        float floatUp=.69f+age*(.26f+.47f*p.v)+age*age*.064f;
        auto point=lens.project(x+.139f*sinf(x+age*2.5f)+age*.11f,z,floatUp);
        float k=pulse(age,0,.39f,.81f+p.u,.98f+1.79f*p.u)*pulse(t,3.58,4.25,6.91,7.76);
        float brightness=.46f+.54f*sq(sinf(age*3.75f+13.f*p.u));
        float r=clamp((.008f+.016f*p.uv.y)*point.scale,.37f,1.68f);
        film.flare(point.p,r,mix(cream,amber,p.u*.64f),k*brightness*.96f,i%9?0:8*k,camera.cs);
    }
}
} // namespace meadow



