const {chromium}=require('playwright');
const path=require('path');
const fs=require('fs');
(async()=>{
  const browser=await chromium.launch({headless:true});
  const page=await browser.newPage({viewport:{width:1440,height:1000}});
  const errors=[],actions=[];
  page.on('pageerror',error=>errors.push(error.message));
  await page.route('**/api/me',route=>route.fulfill({json:{authenticated:true,user_id:'10',username:'Dairyum'}}));
  let room={guild_id:'1',session_id:'fixture',active:true,member_count:8,can_control:true,paused:false,position:42,
    current:{id:'now',video_id:'abcdefghijk',title:'The world after dark · Community premiere',duration:600},
    queue:[{id:'next',video_id:'12345678901',title:'A journey beyond the stars',duration:480,votes:5,voted:false},
           {id:'last',video_id:'zyxwvutsrqp',title:'Building a world together',duration:210,votes:3,voted:false}]};
  await page.route('https://i.ytimg.com/**',route=>route.fulfill({status:200,contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="120" height="68"><rect width="120" height="68" fill="#273765"/><circle cx="80" cy="35" r="21" fill="#7665b1"/></svg>'}));
  await page.route('**/api/cinema/1',route=>{
    if(route.request().method()==='POST'){
      const data=route.request().postDataJSON();actions.push(data);
      if(data.action==='vote'){room.queue.forEach(t=>t.voted=t.id===data.item_id);room.queue.find(t=>t.id===data.item_id).votes++;}
      if(data.action==='pause')room.paused=true;
      if(data.action==='resume')room.paused=false;
      if(data.action==='add')room.queue.push({id:'added',video_id:'11111111111',title:'Added by the community',duration:60,votes:0,voted:false});
    }
    return route.fulfill({json:room});
  });
  await page.addInitScript(()=>{
    window.playerCalls=[];
    window.YT={Player:class{
      constructor(target,options){this.options=options;this.state=1;this.time=42;const iframe=document.createElement('iframe');target.replaceWith(iframe);this.iframe=iframe;setTimeout(()=>options.events.onReady(),10);}
      getIframe(){return this.iframe;} loadVideoById(data){window.playerCalls.push(['load',data]);this.state=1;}cueVideoById(data){window.playerCalls.push(['cue',data]);this.state=5;}
      pauseVideo(){window.playerCalls.push(['pause']);this.state=2;}playVideo(){window.playerCalls.push(['play']);this.state=1;}
      seekTo(time){window.playerCalls.push(['seek',time]);this.time=time;}getCurrentTime(){return this.time;}getPlayerState(){return this.state;}destroy(){this.iframe.remove();}
    }};
  });
  await page.goto('http://127.0.0.1:5579/cinema/1',{waitUntil:'domcontentloaded'});
  await page.getByRole('heading',{name:'Choose the next scene'}).waitFor();
  fs.mkdirSync('assets/media',{recursive:true});
  await page.screenshot({path:path.resolve('assets/media/cinema-preview.png'),fullPage:true});
  await page.getByRole('button',{name:'↑ Vote 5'}).click();
  await page.getByRole('button',{name:'✓ Your vote 6'}).waitFor();
  await page.getByLabel('YouTube video link').fill('https://youtu.be/11111111111');
  await page.getByRole('button',{name:'Add',exact:true}).click();
  await page.getByRole('heading',{name:'Added by the community'}).waitFor();
  await page.getByRole('button',{name:'Join playback'}).click();
  await page.waitForFunction(()=>window.playerCalls.some(call=>call[0]==='load'));
  await page.getByRole('button',{name:'Ⅱ Pause',exact:true}).click();
  await page.getByText('Paused together',{exact:true}).waitFor();
  await page.waitForFunction(()=>window.playerCalls.some(call=>call[0]==='pause'));
  await page.getByRole('button',{name:'▶ Resume',exact:true}).click();
  await page.getByText('Now showing',{exact:true}).waitFor();
  await page.setViewportSize({width:390,height:844});
  await page.reload({waitUntil:'domcontentloaded'});
  await page.getByRole('heading',{name:'Choose the next scene'}).waitFor();
  if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth))throw new Error('Mobile cinema overflows');
  await page.screenshot({path:path.resolve('assets/media/cinema-mobile-preview.png'),fullPage:true});
  if(!['vote','add','pause','resume'].every(action=>actions.some(value=>value.action===action&&value.session_id==='fixture')))throw new Error('Missing bound room action');
  if(errors.length)throw new Error(errors.join('\n'));
  console.log('Cinema desktop/mobile previews, voting, additions and synchronized player controls passed.');
  await browser.close();
})().catch(error=>{console.error(error);process.exit(1)});
