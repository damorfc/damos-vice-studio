import {MeshoptDecoder} from './vendor/meshoptimizer/meshopt_decoder_reference.js';
import * as THREE from './vendor/three/build/three.module.min.js';
import {GLTFLoader} from './vendor/three/examples/jsm/loaders/GLTFLoader.js';
import {OrbitControls} from './vendor/three/examples/jsm/controls/OrbitControls.js';
export async function decode(data){
 const manager=new THREE.LoadingManager()
 manager.setURLModifier(url=>{if(!/^(data:|blob:)/.test(url))throw Error('External resources disabled');return url})
 const {scene}=await new GLTFLoader(manager).setMeshoptDecoder(MeshoptDecoder).parseAsync(data,'')
 const box=new THREE.Box3().setFromObject(scene), radius=box.getBoundingSphere(new THREE.Sphere()).radius
 if(!(radius>0&&Number.isFinite(radius)))throw Error('No visible geometry')
 scene.position.sub(box.getCenter(new THREE.Vector3()))
 const group=new THREE.Group();group.add(scene);group.scale.setScalar(1/radius)
 return group
}
export function release(group){
 group.traverse(o=>{
  o.geometry?.dispose()
  for(const m of [].concat(o.material||[])){
   for(const t of Object.values(m))if(t?.isTexture){t.dispose();t.image?.close?.()}
   m.dispose()
  }
 })
}
export function preview(canvas,group){
 const renderer=new THREE.WebGLRenderer({canvas,alpha:true,antialias:true})
 renderer.setPixelRatio(Math.min(devicePixelRatio,2))
 const scene=new THREE.Scene(),camera=new THREE.PerspectiveCamera(40,1,.01,50)
 const orbit=new OrbitControls(camera,canvas)
 orbit.minDistance=.45;orbit.maxDistance=10;orbit.enablePan=false
 const light=new THREE.DirectionalLight(0xffffff,3);light.position.set(4,6,5)
 scene.add(group,new THREE.HemisphereLight(0xffffff,0x9582a9,2),light)
 function reset(){camera.position.set(1,.45,3.2);orbit.target.set(0,0,0);orbit.update();draw()}
 function draw(){renderer.render(scene,camera)}
 function size(){const w=canvas.clientWidth,h=canvas.clientHeight;if(!w||!h)return
  renderer.setSize(w,h,false);camera.aspect=w/h;camera.updateProjectionMatrix();draw()}
 const observer=new ResizeObserver(size);observer.observe(canvas)
 orbit.addEventListener('change',draw);size();reset()
 return {reset,dispose(){observer.disconnect();orbit.dispose();renderer.dispose();release(group)}}
}
