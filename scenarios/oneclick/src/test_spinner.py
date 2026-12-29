"""Check 100 equal draw intervals and the wheel pointer, including a redraw after Back."""
from playwright.sync_api import sync_playwright
from test_story import HTML

def main():
    with sync_playwright() as pw:
        b=pw.chromium.launch(channel='chrome',headless=True)
        p=b.new_page(viewport=dict(width=360,height=470),reduced_motion='reduce',offline=True)
        p.goto(HTML.as_uri())
        for lang in ['ko','en']:
            result=p.evaluate("""lang=>{
                if(english!==(lang==='en'))toggleLanguage();
                poster();playStart();show('19');
                const random=Math.random, later=window.setTimeout;
                let done, calls=0;
                const hits=[], problems=[];
                // Run the delayed result callback without waiting for CSS transitions.
                window.setTimeout=(f,delay,...args)=>delay===180&&spinning?(done=f,0):later(f,delay,...args);
                try{
                    for(let k=0;k<100;k++){
                        if(k)goBack();
                        if(scene.id!=='19'||roll!==null)throw Error("Stale wheel after Back at "+k);
                        Math.random=()=>{calls++;return (k+0.5)/100};
                        document.querySelector('#actions .primary').click();
                        spin();
                        if(!spinning||typeof done!=='function')throw Error('No animation '+k);
                        const disc=document.querySelector('.disc');
                        const angle=parseFloat(disc.style.transform.slice(7)), distance=Math.abs((angle+180)%360-180);
                        if(!getComputedStyle(disc).backgroundImage.includes('4%'))throw Error('No 4% sector');
                        if((distance<7.2)!==(k<4)||roll!==k||calls!==k+1)problems.push(k);
                        done();done=undefined;
                        if(scene.id==='20')hits.push(k);
                        if(scene.id!==(k<4?'20':'21'))problems.push(k);
                    }
                }finally{
                    window.setTimeout=later; Math.random=random;
                }
                return {hits,problems,calls};
            }""",lang)
            assert result=={'hits':[0,1,2,3],'problems':[],'calls':100},result
            print('PASS',lang,'all 100 draw intervals, 4/96, pointer and Back, one draw per spin')
        b.close()

if __name__=='__main__':
    main()
