// Portrait preview of Written's garden-to-card sequence.
// Screen coordinates are in 440 x 956 points. World sky positions are angles.
#include <CoreGraphics/CoreGraphics.h>
#include <ImageIO/ImageIO.h>
#include <dispatch/dispatch.h>
#include <algorithm>
#include <cmath>
#include <vector>
#include <cstdio>
#include <cstdint>
#include <random>
#include <string>
#include <array>
#include <cassert>
#include "Sky.hpp"
using namespace std;
using C = float __attribute__((ext_vector_type(4)));
using P = float __attribute__((ext_vector_type(2)));
constexpr float pi=M_PI, tau=2*pi;
constexpr P ctr={220,478};
constexpr C white={1,1,1,0}, cream={1,.91,.72,0}, amber={1,.585,.21,0}, blue={.36,.68,1,0}, ice={.72,.87,1,0};
constexpr C paper={243.f/255,239.f/255,233.f/255,0};
inline float sat(float a){return min(1.f,max(a,0.f));}
inline float sq(float a){return a*a;}
inline float len(P a){return sqrtf(a.x*a.x+a.y*a.y);}
inline P vec(float a){return P{cosf(a),sinf(a)};}
inline P rot(P p, P cs){return P{p.x*cs.x-p.y*cs.y,p.x*cs.y+p.y*cs.x};}
inline P inv(P p, P cs){return rot(p,P{cs.x,-cs.y});}
inline P norm(P p){return p/max(len(p),0.00001f);}
inline float smooth(float k){k=sat(k);return k*k*(3-2*k);}
inline float e(float x,float a,float b){return smooth((x-a)/(b-a));}
inline float ease(float x,float a,float b){float f=sat((x-a)/(b-a));return f*f*f*(10+f*(6*f-15));}
inline float pulse(float x,float a,float b,float c,float d){return e(x,a,b)*(1-e(x,c,d));}
template<typename V> inline V mix(V a,V b,float k){return a+(b-a)*k;}
inline uint32_t hashI(uint32_t k){k^=k>>16;k*=0x7feb352du;k^=k>>15;k*=0x846ca68bu;k^=k>>16;return k;}
inline float random01(uint32_t a){return float(hashI(a)>>8)*(1.f/16777216);}
static mt19937 rng(38512);
inline float rnd(){return (rng()>>8)*(1.f/16777216);}
inline float rnd(float a,float b){return mix(a,b,rnd());}
inline int ri(int n){return int(rnd()*n);}
inline float hnoise(float x,float y){
    int a=floorf(x), b=floorf(y); float u=smooth(x-a),v=smooth(y-b);
    uint32_t h=a+7919*b;return mix(mix(random01(h),random01(h+1),u),mix(random01(h+7919),random01(h+7920),u),v);
}
struct Img {
    int w=0,h=0;
    vector<C> data;
    void alloc(int W,int H){w=W;h=H;data.resize(w*h);}
    void load(const char *path){
        auto url=CFURLCreateFromFileSystemRepresentation(nullptr,(const UInt8*)path,strlen(path),false);
        auto in=CGImageSourceCreateWithURL(url,nullptr); assert(in);
        auto im=CGImageSourceCreateImageAtIndex(in,0,nullptr);
        alloc((int)CGImageGetWidth(im),(int)CGImageGetHeight(im));
        vector<uint8_t> p(w*h*4);auto space=CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
        auto ctx=CGBitmapContextCreate(p.data(),w,h,8,w*4,space,kCGImageAlphaPremultipliedLast);
        CGContextDrawImage(ctx,CGRectMake(0,0,w,h),im);
        for(int i=0;i<w*h;i++){auto a=&p[i*4];data[i]=C{float(a[0]),float(a[1]),float(a[2]),float(a[3])}/255;}
        CGContextRelease(ctx);CGColorSpaceRelease(space);CGImageRelease(im);CFRelease(in);CFRelease(url);
    }
    inline C sample(float x,float y)const{
        x=max(0.f,min(x,float(w)-1.01f));y=max(0.f,min(y,float(h)-1.01f));
        int ix=int(x),iy=int(y);auto d=&data[iy*w+ix];float u=x-ix;
        return mix(mix(d[0],d[1],u),mix(d[w],d[w+1],u),y-iy);
    }
};
Img rose,back,dome;
static auto queue=dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0);
struct Camera {
    float t,f,yaw,pitch,roll,now;
    P cs;
    Camera(float time):t(time),now(time) {
        float up=ease(t,2.62,5.45);
        f=465-71*e(t,1.96,3.76)+150*ease(t,3.95,5.81)+16*e(t,6.2,11.3);
        pitch=1.035*up+.032*e(t,.65,3.1)+.019*e(t,5.21,11.8);
        yaw=.038f*e(t,1,3.4)-.057f*e(t,3.6,5.6)+.023f*e(t,5.4,11);
        roll=.42f*ease(t,2.29,4.65)-.465f*ease(t,4.1,6.75)+.04f*e(t,6.5,10.1);
        cs=vec(roll);
    }
    // A single camera moves from among the flowers to above the canopy.
    static float retreat(float t) {
        return .165f*e(t,0,2.55f)+.835f*ease(t,1.68f,5.49f);
    }
    // The retreat finishes before the skyward tilt begins.
    void crane(float seconds) {
        now=seconds;
        float wide=retreat(now);
        float tip=ease(now,5.78,8.50);
        float drift=e(now,4.89,6.36);
        f=416-85*wide+5*drift+208*ease(now,6.37,8.81);
        pitch=-.203f-.159f*wide+1.429*tip+.019*e(t,5.21,11.8);
        yaw=.021f*e(now,1,3.4)-.04f*e(now,5.55,8.60)+.023f*e(t,5.4,11);
        roll=-.018f*pulse(now,2.45,4.47,4.47,5.96)+.42f*ease(now,5.78,7.65)-.465f*ease(now,7.10,9.75)+.04f*e(t,6.5,10.1);
        cs=vec(roll);
    }
    inline P project(P p, float depth=1)const{
        float a=pitch-p.y;if(abs(a)>1.2f)return P{-3000,-3000};
        float y=f*tanf(a),x=sqrtf(f*f+y*y*.55f)*tanf(p.x-yaw);
        return ctr+rot(P{x,y},cs)*depth;
    }
    inline P direction(P p)const{
        P q=inv(p-ctr,cs);
        return P{yaw+atanf(q.x/sqrtf(f*f+.55f*q.y*q.y)),pitch-atanf(q.y/f)};
    }
};
static void prepare(){
    rose.load("rose.png"); back.load("card.png");
    dome.alloc(2250,3100);
    dispatch_apply(dome.h,queue,^(size_t iy){
        float y=2.08f-iy*.001f;
        for(int ix=0;ix<dome.w;ix++){
            float x=ix*.001f-1.125f;
            auto p=night::sky(x,y);dome.data[iy*dome.w+ix]=C{p.r,p.g,p.b,0.f};
        }
    });

}
struct Film {
    int w,h;
    float s;
    vector<C> buf;
    vector<uint8_t> bytes;
    Film(int width):w(width),h(int(roundf(width*478.f/440.f))*2),s(width/440.f),buf(w*h),bytes(w*h*4){}
    void glow(P p,float radius,C hue,float energy=1,float axial=1) {
        if(energy<.0001f || radius<=0)return;
        p=p*s-.5f;float r=radius*s;
        float rx=max(.95f,r),ry=max(.95f,r*axial);
        const int x0=max(0,int(p.x-rx)),x1=min(w-1,int(p.x+rx+1));
        const int y0=max(0,int(p.y-ry)),y1=min(h-1,int(p.y+ry+1));
        if(x0>x1||y0>y1)return;
        float fx=1/rx,fy=1/ry;
        C col=hue*energy*min(1.f,r/.95f);
        for(int y=y0;y<=y1;y++) {
            float v=1-sq((y-p.y)*fy);
            for(int x=x0;x<=x1;x++){
                float a=max(0.f,v-sq((x-p.x)*fx));buf[y*w+x]+=col*(a*a*a*a);
            }
        }
    }
    void flare(P p,float r,C color,float energy,float rays=0,P cs=P{1,0}){
        if(energy<=.0001f||r<=0)return;
        if(r>.64f) {
            glow(p,11*r,color,energy*.10f);
            glow(p,4.6*r,color,energy*.28f);
        }
        glow(p,1.73f*r,mix(color,white,.43f),energy);
        if(rays<.2f)return;
        for(int i=0;i<2;i++){
            P dir=i?cs:P{-cs.y,cs.x};
            float l=rays*(i?.72f:1.f);
            for(float q=0;q<l;q+=max(.5f,.72f*r)){
                float k=1-q/l;
                float a=k*k*energy*.46f;
                for(float side:{-1.f,1.f})glow(p+dir*(side*q),max(.67f,r*(.36f+.64f*k*k)),color,a);
            }
        }
    }
    void finish(int frame) {
        dispatch_apply(h,queue,^(size_t iy){
            for(int i=iy*w;i<(iy+1)*w;i++){
                float grain=(random01(i+997*(frame%19))-.5f)*.009f;
                C val=buf[i];
                for(int k=0;k<3;k++) {
                    float v=val[k];
                    if(v>1)v=1;
                    bytes[4*i+k]=uint8_t(sat(v+grain)*255+.5f);
                }
                bytes[4*i+3]=255;
            }
        });
    }
};


struct Star {P world; float lum,sz,freq,seed,z; C color;};
vector<Star> stars;
struct Seed {P uv;float u,v,w,d;};
vector<Seed> dust;
void seedStars(){
    for(int i=0;i<18700;i++){
        P p={rnd(-1.08,1.08),rnd(-1.0,2.02)};
        if(i<5300) p.x=(p.y-1.06)*.72f+(.08f*cosf(12*p.y)) + (rnd()+rnd()+rnd()-1.5f)*.27f;
        float r=rnd(),q=powf(r,13);
        float size=(.23f+.36f*r+q*1.01f)*rnd(.8f,1.25f);
        float l=(.1f+.18f*r+q*.68f)*rnd(.5,1.05);
        if(i<5300) {size*=.59f;l*=.86f;}
        C c=mix(blue,white,rnd(.25f,.98f));
        if(rnd()<.21f)c=mix(cream,amber,rnd(0,.49));
        stars.push_back({p,l,size,rnd(1.3,4.2),rnd(0,tau),1+powf(rnd(),3)*.18f,c});
    }
    for(int k=0;k<1800;k++)dust.push_back({P{rnd(),rnd()},rnd(),rnd(),rnd(),rnd()});
}
void paintSky(Film& f,Camera cam){
    float t=cam.t;
    float dusk=e(t,.08,1.44),depth=e(t,7.2,10.84);
    float nova=pulse(t,5.92,7.17,7.48,8.92);
    dispatch_apply(f.h,queue,^(size_t y){
        for(int x=0;x<f.w;x++){
            P uv=P{x+.5f,y+.5f}/f.s;
            P p=cam.direction(uv);
            C sky=dome.sample((p.x+1.125f)*1000,(2.08f-p.y)*1000);
            float top=sat(.5f+p.y*.62f);
            float edge=sat(.75f*sq((uv.x-220)/220)+.8f*sq((uv.y-478)/478));
            C twi=mix(C{1,.763f,.607f,0},C{.553f,.401f,.59f,0},smooth(top*1.65f));
            twi=mix(twi,C{.131f,.18f,.354f,0},smooth(1.7f*top-.64f));
            twi+=sky*.31f;
            float phase=e(t+.28f*p.y,.08f,1.54f);
            float dark=e(t+.28f*p.y,.61f,2.51f);
            C day=mix(C{1.f,.908f,.833f,0},C{.702f,.788f,.875f,0},smooth(1.53f*p.y));
            float haze=phase<1?.068f*(1-dark)*sat(.5f+.56f*night::haze::noise(5*p.x,14*p.y)):0;
            C col=mix(mix(day+haze,twi,phase),sky,dark);

            col*=1.f-.14f*edge*dusk;
            col+=C{.014,.017,.033,0}*nova;
            col=mix(col,col*C{.52,.68,.84,1}+C{.003,.025,.032,0},depth);
            f.buf[y*f.w+x]=col;
        }
    });
    // Subpixel stars with a range of apparent distances, fixed on the celestial sphere.
    for(auto st:stars){
        P p=cam.project(st.world,st.z);
        if(p.x< -24||p.x>464||p.y< -24||p.y>980)continue;
        float m=.775f+.225f*sinf(st.freq*cam.now+st.seed);
        float flick=powf(sat(1-abs(sinf(cam.now*.85f+st.seed*11))*8),2);
        float bright=st.lum*m*e(t+st.world.y*.32f, .46f+st.seed*.12f,2.63f);
        bright*= (1+nova*(.46f+st.seed*.15f))*(1-.73f*e(t,6.95f,8.2f));
        float radius=st.sz*cam.f/510*(1+.23f*nova);
        if(radius<.86f)f.glow(p,radius*1.52f,st.color,bright);
        else f.flare(p,radius,st.color,bright*(1+flick*.88f),radius>1.32f?radius*(2.5f+4*flick):0,cam.cs);
    }
    // A lit lunar arc with a cool earthlit night side.
    P moon=cam.project(P{.224f,.505f-.321f*ease(cam.now,6.24,8.58)});
    float mr=39.f*cam.f/465;
    float visible=pulse(t,.63,2.02,4.72,5.62);
    if(visible>0&&moon.y<1120) {
        f.glow(moon,mr*6.6,blue,.205*visible);
        f.glow(moon,mr*3.2,ice,.27*visible);
        f.glow(moon,mr*1.8,cream,.25*visible);
        int x0=max(0,int(f.s*(moon.x-1.05f*mr))),x1=min(f.w,int(f.s*(moon.x+1.05f*mr)));
        int y0=max(0,int(f.s*(moon.y-1.05f*mr))),y1=min(f.h,int(f.s*(moon.y+1.05f*mr)));
        P lit=vec(cam.roll+2.37f);
        for(int y=y0;y<y1;y++)for(int x=x0;x<x1;x++){
            P q=inv((P{x+.5f,y+.5f}/f.s-moon)/mr,lit);
            float rad=len(q); if(rad>1.02f)continue;
            float light=q.x-.375f*sqrtf(max(0.f,1.f-q.y*q.y));
            float mask=e(1-rad,-.011,.011), illuminated=e(light,-.013,.013);
            float n=hnoise(q.x*7+5,q.y*9+11)*.68f+.32f*hnoise(q.x*23,q.y*24);
            C dark=C{.185f,.26f,.404f,0}*(.70f+.38f*n);
            C bright=mix(C{1,.805,.565,0},C{1,.989,.91,0},.37f+n*.64f+light*.31f);
            C col=mix(dark,bright,illuminated)+ice*e(rad,.965,1)*.24f;
            auto &dst=f.buf[y*f.w+x];
            dst=mix(dst,col,visible*mask);
        }
        f.glow(moon+rot(P{.63f*mr,0},lit),mr*1.7,cream,.165*visible);
    }
}
#include "Meadow.hpp"

// Each point on the tail follows the previous position of the comet's head.
P cometPath(float t) {
    float v=(t-5.21f)/1.30f;
    return P{514.f-688.f*v+45*sinf(v*pi),118.f+681.f*v-61*sinf(v*pi)};
}
void comet(Film& f,Camera cam) {
    float t=cam.t;
    if(t<5.12 || t>7.95) return;
    auto head=cometPath(t);
    auto axis=norm(cometPath(t-.01)-head);
    auto across=P{-axis.y,axis.x};
    float fade=pulse(t,5.12f,5.42f,6.21f,7.39f);
    for(int k=0;k<630;k++){
        float u=(k+.5f)/630, time=t-u*1.04f;
        P p=cometPath(time);
        if(p.x>514||p.x< -89||p.y>1000)continue;
        float w=powf(1-u,2.05)*fade;
        float width=3+22*sqrtf(u)+12*u;
        C shade=mix(C{.23,.72,1,0},C{.48,.26,.94,0},smooth(u*1.8f));
        f.glow(p,width*3.2,shade,w*.0041f);
        f.glow(p,width,shade,w*.045f);
        f.glow(p,2.3f+3.2f*u,ice,w*.35f);
        f.glow(p+across*((3+19*u)*sinf(u*2.3f)),4+2*u,amber,w*.12f);
        for(int h=1;h<=3;h++){
            float delta=h*2.143f;
            float off=(1+u*39)*sinf(6.1f*u+delta+.99f*t);
            f.glow(p+across*off,2.0f+.85f*float(h),h==1?cream:blue,.105f*w);
        }
    }
    for(int i=0;i<1570;i++){
        auto d=dust[i];
        float time=5.275f+1.31f*d.u,age=t-time;
        if(age<0||age>1.53f)continue;
        P p=cometPath(time);
        float v=(d.v-.5f);
        p+=axis*(-age*(64+205*d.d))+across*((v*143+26*sinf(6*d.w+time*4))*age+v*5.f);
        p.y+=age*age*45.f;
        float lum=powf(1-sat(age/(.33f+1.16f*d.w)),1.8f)*(.32f+d.d*.67f);
        f.flare(p,d.d*.98f+.23f,d.v>.48?ice:cream,lum,i%47==0?lum*8:0);
    }
    f.glow(head,142,blue,.47f);
    f.glow(head,51,ice,.76f);
    f.glow(head,22,cream,1.1);
    f.flare(head,6.1f,white,2.29f,51,vec(.13f));
    f.glow(head,109,ice,.34f,.035);
    f.glow(head,250,blue,.08f,.028);
}
struct Orb {
    P rest;   // position on the card, centered
    P near;   // center of mass before gathering
    float r, phase, seed, sign;
    C color;
    float form(float t)const{return e(t,6.03f+seed*.83f,7.57f+seed*.54f);}
    float join(float t)const{return ease(t,7.62f+seed*.71f,9.37f+seed*.58f);}
    P here(float t)const {
        float f=join(t);
        P a=near-ctr;
        P q=rot(a,vec(.13f*sinf(t*1.27f+phase)+.65f*f))*(1.f-.16f*e(t,6.75f,8.27f));
        q+=P{sin(t*1.6f+phase),cosf(t*1.8f+phase)}*9;
        return ctr+q*(1-f);
    }
};
struct Spark {
    P world;float depth, u,v; int group;float phase,r;
    P target;
};
vector<Orb> orbs;
vector<Spark> starsToCard;
// Travel the concave corners of the actual Swift plate at constant arc speed.
// The second line is ten points farther in, centered on the same four stars.
P rails(float frac,bool inner=false){
    float radius=inner?37.f:25.f,delta=inner?10.f:0.f;
    float reach=sqrtf(sq(radius)-sq(delta)),start=asinf(delta/radius);
    float sw=2*(134-reach),sh=2*(224-reach),arc=radius*(pi*.5f-2*start);
    float distance=frac*(2*(sw+sh)+4*arc);
    P out={-134+reach,-224+delta};
    for(int i=0;i<4;i++){
        P dir=vec(pi*.5f*i),normal={-dir.y,dir.x};
        float span=(i%2)?sh:sw;
        if(distance<span)return out+dir*distance;
        distance-=span;
        P center=out+dir*(span+reach)-normal*delta;
        if(distance<arc){
            float a=start+distance/radius;
            return center+(normal*sinf(a)-dir*cosf(a))*radius;
        }
        distance-=arc;
        out=center-dir*delta+normal*reach;
    }
    return out;
}
struct Card {
    float scale,angle,tilt,shear;
    P dir,center;
    Card(float t) {
        float open=e(t,8.17,10.92),hover=e(t,10.8,12.05);
        scale=.82f+.199f*open+.036f*pulse(t,9.31f,10.56f,10.56f,11.49f)+.016f*hover;
        angle=-.145f*(1-ease(t,8.46,10.95))+.019f*pulse(t,10.f,10.98f,10.98f,12);
        tilt=-.50f*(1-ease(t,8.38,11.0));
        shear=sinf(tilt)*.00084f;
        dir=vec(angle);
        center=ctr+P{0,13*(1-open)-3*sinf(t*1.77f)*hover};
    }
    P project(P p)const{
        return center+rot(P{p.x*cosf(tilt),p.y}*(scale/(1+shear*p.x)),dir);
    }
    P local(P p)const{
        P a=inv(p-center,dir)/scale;
        float x=a.x/(cosf(tilt)-shear*a.x);
        return P{x,a.y*(1+shear*x)};
    }
};
void seedMerge() {
    // Distribute the clusters through the same volume as the background stars.
    Camera c(6.95);
    vector<P> points;
    for(int k=0;k<53;k++){
        P p{0,0};float score=-1;
        for(int a=0;a<44;a++){
            P trial=P{rnd(7,433),rnd(64,891)};
            float gap=200;
            for(auto q:points)gap=min(gap,len(q-trial));
            if(gap>score){p=trial;score=gap;}
        }
        points.push_back(p);
    }
    sort(points.begin(),points.end(),[](P a,P b){
        auto angle=[](P a){float theta=atan2f(a.y-478,a.x-220)+2.04f;return theta<0?theta+tau:theta;};
        return angle(a)<angle(b);
    });
    auto append=[](P mid,P target,int k){
        C warm=mix(amber,cream,rnd(.02,.81));
        float sign=rnd()>.5?1:-1;
        orbs.push_back({target,mid,rnd(3.5f,6.7f),rnd(0,tau),rnd(),sign,(k%5==1||k%8==4)?ice:warm});
    };
    vector<P> core;
    vector<P> edge;
    for(auto p:points){if(len(p-ctr)<181)core.push_back(p);else edge.push_back(p);}
    for(int i=0;i<edge.size();i++)append(edge[i],rails(float(i)/edge.size()),i);
    for(int i=0;i<core.size();i++){
        P d=vec(-2.04f+tau*i/core.size());
        P target=d*(i%2?112.f:55.f);
        if(i==0)target=P{0,-160};
        if(i==int(core.size())/2)target=P{0,136};
        append(core[i],target,i+3);
    }
    // Map each star to a real gold ornament, rail or ray, rather than a rectangle of noise.
    vector<P> ornaments;
    for(int y=0;y<480;y++)for(int x=0;x<300;x++){
        auto a=back.sample(x*4+1,y*4+1);
        if(a.r>.55f&&a.g>.43f&&a.r-a.b>.16f&&a.a>.91f)
            ornaments.push_back(P{float(x-150),float(y-240)});
    }
    if(ornaments.empty()){fprintf(stderr,"Card artwork needs new gilt samples.\n");exit(4);}
    for(int j=0;j<orbs.size();j++){
        Orb a=orbs[j];
        for(int i=0;i<28;i++){
            P p=a.near+vec(tau*rnd())*(rnd(11,129));
            P local=c.direction(p);
            P target=ornaments[ri(ornaments.size())];float best=len(target-a.rest);
            for(int tries=0;tries<11;tries++){
                auto alt=ornaments[ri(ornaments.size())];float dist=len(alt-a.rest);
                if(dist<best){target=alt;best=dist;}
            }
            starsToCard.push_back({local,1.f,rnd(),rnd(),j,rnd(0,tau),rnd(.31f,1.11f),target});
        }
    }
}
P coreAt(Orb o,Card card,float t) {
    float j=o.join(t);
    P src=o.here(t);
    P dest=card.project(o.rest);
    return src+(dest-ctr)*j+vec(o.phase+.92f*j)*sin(pi*j)*32;
}
P sparkAt(const Spark& a,const Orb &o,Camera cam,Card card){
    float t=cam.t;
    float k=ease(t,6.03f+o.seed*.78f+a.u*.26f,7.35f+o.seed*.55f+a.v*.43f);
    float b=ease(t,8.56f+o.seed*.58f+a.v*.37f,9.85f+a.u*.76f);
    P pos=coreAt(o,card,t);
    P st=cam.project(a.world);
    P swirl=rot(st-pos,vec(o.sign*(1.18f+a.v*.89f)*k))*(1-k);
    P around=vec(a.phase+o.sign*t*(.75f+a.u*1.5f))*(k*(1-b)*(4+9*a.v));
    return pos+swirl+around+(card.project(a.target)-pos)*b;
}


void formCard(Film& f,Camera cam,Card card){
    float t=cam.t;
    if(t<8.34f)return;
    float shape=e(t,8.54,9.71),lit=pulse(t,9.32,10.04,10.04,10.89);
    float settle=e(t,9.69,10.98);
    float sweep=mix(-410.f,420.f,e(t,10.33,12.39));
    float shimmer=pulse(t,10.22,10.78,11.85,12.3);
    dispatch_apply(f.h,queue,^(size_t y){
        for(int x=0;x<f.w;x++){
            P q=card.local(P{x+.5f,y+.5f}/f.s);
            float u=q.x,v=q.y;
            float dx=abs(u)-133,dy=abs(v)-223;
            float edge=sqrtf(sq(max(dx,0.f))+sq(max(dy,0.f)))+min(max(dx,dy),0.f)-17.f;
            auto &pix=f.buf[y*f.w+x];
            float bx=134-abs(u),by=224-abs(v);
            float local=min(min(bx,by),sqrtf(bx*bx+by*by)-25);
            float glint=sq(sat(1-abs(local)/43));
            float outer=sq(sat(1-max(edge,0.f)/155));
            pix+=C{.20,.42,.82,0}*(outer*shape*(.22f+.32f*lit));
            pix+=amber*(glint*.42f*lit+outer*lit*.15f);
            if(edge>1.8f)continue;
            C plate=back.sample((u+150)*4-.5,(v+240)*4-.5);
            float alpha=plate.a; if(alpha<.002f)continue;
            plate/=alpha;
            float dist=len(q);
            float filigree=sat((plate.r-plate.b)*2.5f);
            float noise=hnoise(u*.033f,v*.031f);
            // The light pools along the brass rails, floods inward, then exposes the gold W.
            float arrival=9.61f+.64f*sat((-edge-5)/145)+.12f*sinf(v*.021f)+.135f*(noise-.5f);
            float material=e(t,arrival-.52f,arrival+.30f);
            float burn=pulse(t,arrival-.44,arrival,arrival+.01,arrival+.55);
            float fill=e(t,arrival-.14f,arrival+.44f);
            float rays=filigree*e(t,9.02+noise*.64,9.9+noise*.54)*e(dist,48,53);
            float seal=e(t,10.02,10.76);
            C nightInk=C{.048f,.096f,.198f,0};
            C color=mix(nightInk,plate,fill);
            color=mix(color,plate,rays);
            if(dist<51.0f)color=mix(color,plate,seal);
            color+=mix(C{.28,.44,.6,0},C{1,.72,.29,0},lit)*(.71f*burn);
            color+=cream*((1-settle)*rays*.61f+sq(sat(1-abs(local)/8.f))*.65f*lit);
            float spec=sq(sat(1-abs(u+.64f*v-sweep)/63));
            color+=cream*(shimmer*spec*(.061f+.40f*filigree+.05f*e(dist,81,55)));
            pix=mix(pix,color,max(material,rays)*alpha);
        }
    });
}
void merge(Film& f,Camera cam) {
    float t=cam.t;if(t<3.9)return;
    Card card(t);
    float wake=pulse(t,5.57,6.98,7.05,7.86), light=pulse(t,6.31,7.93,8.50,10.07);
    float rail=pulse(t,8.91,9.85,10.09,10.96);
    formCard(f,cam,card);
    if(t<10.83f){
        for(auto &a:starsToCard){
            auto &o=orbs[a.group];
            P p=sparkAt(a,o,cam,card);
            if(p.x< -28 || p.x>468 || p.y< -28|| p.y>984)continue;
            float k=o.form(t);
            float lift=e(t,5.32f+o.seed*.87f,6.52f+o.seed*.82f);
            float phase=sq(.5f+.5f*sinf(4*t+a.phase));
            float vis=e(t,3.94f,5.05f)*(.27f+.86f*lift+.25f*phase)*(.91f-.58f*k+.35f*rail);
            vis*=1-e(t,9.57f+.41f*a.u,10.24f+.5f*a.v);
            C hue=mix(ice,o.color,.29f+.71f*lift);
            float size=a.r*(.81f+.57f*wake+.42f*light+.07f*rail);
            if(t>6&&t<10.62&&a.r>.55) {
                P last=sparkAt(a,o,Camera(t-.068f),Card(t-.068f));
                float lenTrail=min(1.f,len(p-last)/8.f);
                if(lenTrail>.12f) {
                    int n=min(28,1+int(len(p-last)));
                    for(int j=1;j<=n;j++) {
                        float u=float(j)/n;
                        f.glow(mix(p,last,u),1.46f*size,hue,vis*.33f*lenTrail*sq(1-u));
                    }
                }
            }
            f.flare(p,size,hue,vis*(.62f+.36f*phase),(a.v<.053f)?phase*8*(lift):0);
        }
        for(auto &o:orbs){
            float form=o.form(t),j=o.join(t);
            P p=coreAt(o,card,t);
            float power=(.1f*e(t,4.36,6.18)+.8f*form+.18f*light)*(1-e(t,9.20f+o.seed*.41f,10.33f+o.seed*.37f));
            if(power<.001f)continue;
            float width=(.76f+(o.r-.75f)*form)*(.94f+.11f*sinf(o.phase+4.2f*t))*(1-.58f*j);
            float pulseK=sq(sat(1-abs(7.55f+.57f*o.seed-t)/.44f));
            C hue=mix(o.color,cream,j*.79f);
            if(t>7.74&&t<9.97){
                for(int step=1;step<32;step++) {
                    float q=step/32.f,age=q*.18f;
                    P pt=coreAt(o,Card(t-age),t-age);
                    f.glow(pt,width*(1.75f-q),hue,power*(1-q)*.138f*min(1.f,len(p-pt)*.13f));
                }
            }
            f.glow(p,13*width,hue,power*.126f);
            f.glow(p,5.6f*width,hue,power*.41f);
            f.glow(p,2.14f*width,hue,power*.94f);
            f.glow(p,1.64f*width,white,power*.78f);
            float rays=(.34f+.74f*pulseK)*width*5;
            f.flare(p,width*.59f,hue,power*.80f,rays,vec(o.phase*.048f));
        }
    }
    // The last streaks follow the physical trim and circles on Written's card.
    if(t>8.45&&t<11.22){
        for(int edge=0;edge<2;edge++){
            for(int k=0;k<8;k++) {
                float start=9.01f+random01(k*57+3)*.47f+edge*.12f;
                float u=e(t,start,start+.96);
                if(u<=0)continue;
                for(int j=0;j<220;j++){
                    float q=j/220.f;
                    if(q>u)break;
                    float frac=(k+q)*.125f;
                    P dest=rails(frac,edge!=0);
                    f.glow(card.project(dest),edge==0?2.65f:1.78f,cream,(.16f+sat(1-(u-q)*4)*.68f)*rail);
                }
                f.flare(card.project(rails((k+u)*.125f,edge!=0)),2.1f,cream,rail*pulse(u,0,.16,.86,1),19,card.dir);
            }
        }
        for(int k=0;k<2;k++){
            float r=k==0?112.f:55.f;
            float u=e(t,9.33f+.21f*k,10.3f+.19f*k);
            for(int i=0;i<480*u;i++){
                float q=i/480.f;
                P p=vec(.6f+k*.93f+((k%2)?-1:1)*q*tau)*r;
                f.glow(card.project(p),2.72f,cream,rail*(.126f+.77f*sq(sat(1-(u-q)*6))));
            }
        }
    }
    float flash=pulse(t,9.76,10.26,10.28,10.94);
    if(flash>0){
        f.glow(card.center,266,cream,flash*.23f);
        f.glow(card.center,142,white,flash*.26f);
        f.glow(card.center,301,cream,.46f*flash,.027f);
        f.flare(card.center,4,cream,.79f*flash,96,card.dir);
    }
    if(t>9.74){
        for(int i=0;i<195;i++){
            auto a=dust[i];float age=t-(9.81f+.75f*a.u);
            if(age<=0)continue;
            P dir=vec(a.v*tau);
            P p=card.project(rails(a.v));
            P velocity=norm(p-card.center);
            p+=velocity*(1+age*(21+a.d*98))+dir*10*age;
            p.y-=12*age*age;
            float k=pulse(age,0,.21,.31,1.05+a.d*1.39);
            f.flare(p,.49f+1.15f*a.w,cream,k*(.36f+.73f*a.d),i%19==0?9*k:0);
        }
        P motifs[]={{-126,-216},{0,-172},{126,-216},{-126,216},{0,125},{126,216},{35,-33},{-112,0}};
        for(int i=0;i<8;i++){
            P pt=motifs[i];float time=11.34f+(pt.x+.64f*pt.y)/486.f;
            float k=pulse(t,time-.26f,time,time+.04f,time+.43f);
            f.flare(card.project(pt),2.44f,cream,k*1.15f,26*k,card.dir);
        }
    }
}


void frame(Film& f,float t,int id){
    // Keep the original comet and card clocks intact after the longer garden view.
    float clock=t<2.62f?t:max(2.62f,t-3.f);
    Camera cam(clock);
    cam.now=t;
    if(t<8.81f)cam.crane(t);

    paintSky(f,cam);
    if(t<8.1f) {
        meadow::paint(f,cam);
        meadow::pollen(f,cam);
    }
    comet(f,cam);merge(f,cam);

    f.finish(id);
    if(fwrite(f.bytes.data(),1,f.bytes.size(),stdout)!=f.bytes.size())exit(3);
}
int main(int argc,char** argv){
    if(argc<3)return 2;
    Film f(atoi(argv[1]));
    prepare();seedStars();seedMerge();meadow::seed();
    if(argc>3){
        for(int i=3;i<argc;i++)frame(f,atof(argv[i]),i);
        return 0;
    }
    int fps=atoi(argv[2]);
    for(int i=0;i<fps*16;i++){frame(f,float(i)/fps,i);if(i%fps==0)fprintf(stderr,"%d s\n",i/fps);}
}

