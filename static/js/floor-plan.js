// Orthographic cutaway. World coordinates are shared by the canvas and the link hit areas.
function drawFloorPlan(scene, angles, camera) {
  const links = [...scene.querySelectorAll('.f3d-room')];
  const canvas = scene.querySelector('canvas');
  const w = scene.clientWidth, h = scene.clientHeight;
  const ratio = Math.min(2, window.devicePixelRatio || 1);
  canvas.width = Math.round(w * ratio);
  canvas.height = Math.round(h * ratio);
  const ctx = canvas.getContext('2d');
  ctx.scale(ratio, ratio);

  const cols = Math.ceil(Math.sqrt(links.length));
  const rows = Math.ceil(links.length / cols);
  const middle = Math.ceil(cols / 2);
  const aisle = cols > 1 ? 48 : 0;
  const width = cols * 100 + aisle;
  const depth = rows * 78 + Math.floor(rows / 2) * 30;
  const z = angles.rz * Math.PI / 180, x = angles.rx * Math.PI / 180;
  const c = Math.cos(z), s = Math.sin(z), tilt = Math.cos(x), rise = Math.sin(x);
  const scale = camera.zoom * Math.min(
    (w - 24) / (width * Math.abs(c) + depth * Math.abs(s)),
    (h - 55) / ((width * Math.abs(s) + depth * Math.abs(c)) * tilt + 34 * rise)
  );
  function point(a, b, height = 0) {
    a -= width / 2;
    b -= depth / 2;
    return [w * (0.5 + camera.x) + scale * (a*c - b*s),
      h * (0.5 + camera.y) - 10 + scale * ((a*s + b*c)*tilt - height*rise)];
  }
  function poly(points, color) {
    ctx.beginPath();
    for (const [a,b] of points) ctx.lineTo(a,b);
    ctx.closePath();
    ctx.fillStyle = color;
    ctx.fill();
  }
  function rect(a,b,l,d,height,color) {
    poly([point(a,b,height), point(a+l,b,height), point(a+l,b+d,height), point(a,b+d,height)],color);
  }
  function box(a,b,l,d,base,t,color) {
    function side(u,v,m,n,shade) {
      const face = [point(u,v,base),point(m,n,base),point(m,n,base+t),point(u,v,base+t)];
      poly(face,color);
      poly(face,shade);
    }
    if (rise) {
      const front = b + (c > 0 ? d : 0), end = a + (s > 0 ? l : 0);
      side(a,front,a+l,front,'#301d1240');
      side(end,b,end,b+d,'#22170c64');
    }
    rect(a,b,l,d,base+t,color);
  }

  ctx.shadowColor = '#39251955';
  ctx.shadowBlur = 22 * ratio;
  ctx.shadowOffsetY = 10 * ratio;
  rect(-2,-2,width+4,depth+4,-8,'#82664d');
  ctx.shadowColor = 'transparent';
  box(-2,-2,width+4,depth+4,-8,8,'#e1d5bf');
  // Carpet runners and brass edging along both wings.
  for (let i = 0; i < Math.floor(rows/2); i++) {
    const y = i*186 + 78;
    rect(0,y+4,width,22,0,'#426760');
    for (const dy of [6,23]) rect(0,y+dy,width,1,0,'#d7b780');
  }
  if (aisle) {
    const a = middle*100;
    rect(a+13,0,22,depth,0,'#426760');
    for (const dx of [15,32]) rect(a+dx,0,1,depth,0,'#d7b780');
    if (rows >= 4) {
      // Stair treads and elevator doors at the crossing.
      const b = 156;
      box(a+3,b,42,61,0,2,'#b2997c');
      for (let i=0;i<8;i++) box(a+6,b+i*4,36,3.6,2,12-i*1.4,'#fff5de');
      box(a+5,b+34,38,25,2,16,'#535e61');
      for (const dx of [8,25]) box(a+dx,b+58,15,2,2,13,'#c2c5bf');
      const [tx,ty] = point(a+24,b+46,18);
      ctx.fillStyle = '#fff';
      ctx.font = 'bold ' + Math.max(9,9*scale) + 'px system-ui';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(scale < 1 ? '↕' : 'Лифт',tx,ty);
    }
  }

  const finishes = {
    economy:['#e8d3b7','#76918d'], standard:['#ebd6b9','#597b94'],
    deluxe:['#ddb78e','#b76a4e'], family:['#eed4ad','#628777'], suite:['#cfa47b','#395a56']
  };
  const rooms = links.map((link,i) => {
    const col = i % cols, row = Math.floor(i / cols);
    const a = col*100 + (col >= middle ? aisle : 0);
    const b = row*78 + Math.floor((row+1)/2)*30;
    return {link,a,b,reverse:row%2===1,order:a*s+b*c};
  });
  // Draw farther rooms first so the near partitions cover the furniture.
  for (const {link,a,b,reverse} of rooms.sort((u,v)=>u.order-v.order)) {
    const kind = link.dataset.kind;
    const [wood,accent] = finishes[kind] || finishes.standard;
    const y = (v,d=0) => b + (reverse ? 78-v-d : v);
    function block(u,v,l,d,base,t,color) { box(a+u,y(v,d),l,d,base,t,color); }
    function mat(u,v,l,d,level,color) { rect(a+u,y(v,d),l,d,level,color); }
    mat(0,0,100,78,0,wood);
    for (let i=1;i<12;i++) mat(1,i*6.5,98,.55,0,'#67361030');
    mat(1,1,98,5,0,'#53331c33');
    mat(1,1,5,76,0,'#53331c27');
    const twin = kind === 'family';
    const size = twin ? 23 : kind === 'economy' ? 26 : 39;
    mat(9,13,twin?64:54,42,0,'#faf2e4');
    mat(11,15,twin?60:50,38,0,accent);
    function bed(u) {
      mat(u-1,10,size+4,43,0,'#35221145');
      block(u,8,size,41,0,5,'#856044');
      block(u-1,6,size+2,3,0,15,'#996743');
      block(u,9,size,39,5,5,'#fffefa');
      for (const k of [0,1]) block(u+2+k*size/2,11,size/2-4,8,10,2,'#e7ded2');
      block(u,22,size,2,10,1,'#e5dcd0');
      block(u,36,size,8,10,1,accent);
    }
    bed(twin?14:17);
    if (twin) bed(44);
    block(5,8,9,10,0,7,'#966b4c');
    block(7,10,5,5,7,4,'#fff0ba');
    block(84,11,11,29,0,8,'#9f7147');
    block(86,17,7,14,8,1,'#f3e6ce');
    block(74,20,9,10,0,6,accent);
    if (kind === 'suite' || kind === 'deluxe') {
      block(6,57,kind==='suite'?35:15,13,0,7,accent);
      block(6,68,kind==='suite'?35:15,3,0,12,accent);
    }
    // Low cut walls, glazed window, and a recessed entry.
    block(0,0,100,3,0,8,'#fff9f0');
    block(0,0,60,3,8,9,'#fff9f0');
    block(91,0,9,3,8,9,'#fff9f0');
    if (b === 0 || b+78 === depth) {
      block(60,0,31,3,8,5,'#94cad0');
      block(74,0,2,3,13,2,'#fcffff');
    } else {
      block(60,0,31,3,8,9,'#fff9f0');
    }
    block(0,0,2,78,0,15,'#fffaf2');
    block(98,0,2,78,0,15,'#fffaf2');
    block(0,75,65,3,0,12,'#fffaf2');
    block(83,75,17,3,0,12,'#fffaf2');
    block(65,75,18,3,0,1,'#af854d');
    block(82,60,2,16,0,10,'#92572d');

    const corners = [[0,0],[100,0],[100,78],[0,78]].map(([u,v])=>point(a+u,b+v));
    link.style.clipPath = 'polygon(' + corners.map(([u,v])=>u+'px '+v+'px').join(',') + ')';
    const [left,top] = point(a+52,y(56),4);
    link.firstElementChild.style.left = left+'px';
    link.firstElementChild.style.top = top+'px';
    link.style.visibility = 'visible';
  }
}
