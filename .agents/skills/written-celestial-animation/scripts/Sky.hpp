#pragma once
#include <cmath>
#include <cstdint>
#include <algorithm>

namespace night {
struct RGB {float r,g,b;};
namespace haze {
inline float clamp(float a) {return std::max(0.f,std::min(1.f,a));}
inline float sm(float t) { t=clamp(t); return t*t*(3.f-2.f*t); }
inline float lerp(float a,float b,float t){return a+(b-a)*t;}
inline RGB mix(RGB a, RGB b,float t){return {lerp(a.r,b.r,t),lerp(a.g,b.g,t),lerp(a.b,b.b,t)};}
inline float hash(int x,int y) {
  uint32_t a=uint32_t(x)*0x9e3779b1u+uint32_t(y)*0x5f356495u;
  a=(a^(a>>16))*0x7feb352du; a=(a^(a>>15))*0x846ca68bu;
  return float(a^(a>>16))*(2.f/4294967296.f)-1.f;
}
inline float noise(float x,float y) {
  int i=int(std::floor(x)), j=int(std::floor(y));
  float u=sm(x-i),v=sm(y-j);
  return lerp(lerp(hash(i,j),hash(i+1,j),u),lerp(hash(i,j+1),hash(i+1,j+1),u),v);
}
inline float fbm(float x,float y,int levels,float fall=.57f) {
  float value=0, k=.78f;
  for(int i=0;i<levels;i++){
    value+=k*noise(x,y);
    float nx=1.68f*x+1.21f*y+7.7f;
    y=1.68f*y-1.21f*x-3.43f;x=nx;k*=fall;
  }
  return value;
}
inline float bell(float t){return std::exp(-t*t);}
}
inline RGB sky(float x,float y) {
  using namespace haze;
  float p=fbm(2.35f*x+14,2.6f*y-8,6);
  float q=fbm(3.45f*x-3,3.4f*y+18,5);
  float gran=fbm(31*x+3,31*y,6,.74f);
  float h=y+.065f*p+.035f*q+.005f*gran;
  RGB sky=mix({14,26,51},{4,10,30},sm((h+.38f)/1.84f));
  float teal=sm((h+.2f)/1.5f)*sm(.38f+1.32f*p-.63f*q);
  sky=mix(sky,{9,42,57},.72f*teal);
  sky=mix(sky,{45,39,80},.39f*sm(.25f-.7f*p+.55f*q));
  float twilight=sm((-h-.065f)/1.16f);
  float clouds=fbm(x*2+q+7,y*7+p+21,7);
  sky=mix(sky,{93,70,112},twilight);
  sky=mix(sky,{206,130,144},sm((-h-.36f+.11f*clouds)/.84f)*(.74f-.29f*x));
  sky=mix(sky,{251,177,153},sm((-h-.62f+.06f*clouds)/.57f)*.52f);
  // S and d are distance along and across the galactic plane.
  float s=.556f*x+.8312f*(y-1.05f);
  float d=.8312f*x-.556f*(y-1.05f);
  float curl=fbm(7.2f*s-2.8f,12*d+4,6);
  float eddy=fbm(12*s-17,21*d+7,5);
  float ds=d+.054f*p+.027f*q+.041f*curl+.014f*eddy;
  float u=s+.048f*q+.042f*curl;
  float smoke=fbm(u*7+24,ds*12+13,7,.66f);
  float dust=fbm(u*21-13,ds*41-21,6,.71f);
  float spiral=fbm(u*43+66,ds*91+33,5,.66f);
  float v=ds+.022f*smoke+.01f*dust+.0045f*spiral;
  float band=bell(v*4.22f);
  float core=bell(v*9.6f);
  float width=sm((y+.20f)*1.92f);
  float nebula=clamp(.52f+.29f*smoke+.24f*dust+.12f*spiral+.12f*gran+.16f*q);
  float lane=bell((v+.017f+.022f*smoke+.011f*eddy+.004f*gran)*31);
  float lane2=bell((v-.076f-.026f*curl-.013f*dust)*73);
  float extinction=clamp(.93f*lane+.42f*lane2+.22f*sm(.15f+.7f*smoke-.78f*dust));
  float power=width*(.72f+.28f*bell(s*1.5f))*(.23f*band+.91f*core)*(.35f+1.7f*nebula*nebula)*(1-.94f*extinction);
  float veil=width*bell((ds-.24f+.057f*smoke)*7)*sm(.10f+.50f*dust+.60f*p+.26f*clouds);
  float mist=width*bell(ds*3.11f)*(.7f+.2f*smoke+.24f*clouds+.15f*gran);
  float shift=sm(.22f+.31f*s+.43f*smoke+.45f*p);
  RGB glow=mix({67,66,122},{31,100,113},shift);
  float ashes=sm((power-.45f)*1.2f+.39f*q+.37f*dust)*(.45f+.55f*bell((s+.24f)*2.1f));
  glow=mix(glow,{169,117,99},ashes);
  power-=.43f*std::max(0.f,power-.84f);
  float texture=2.65f*p+1.9f*q+1.65f*gran+1.35f*noise(x*890,y*890);
  return {clamp((sky.r+texture+mist*17+veil*6+power*glow.r)/255),
          clamp((sky.g+texture+mist*17+veil*17+power*glow.g)/255),
          clamp((sky.b+texture+mist*39+veil*22+power*glow.b)/255)};
}
}
