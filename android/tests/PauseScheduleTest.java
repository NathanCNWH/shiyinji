package cn.family.voicediary;

import java.io.File;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.file.Files;
import java.time.Instant;
import java.time.ZoneId;
import java.util.ArrayList;

/** Plain JVM tests. Time is injected, audio is synthetic, no microphone or network. */
public final class PauseScheduleTest {
    private static final ZoneId LOCAL = ZoneId.of("Asia/Shanghai");
    private static final long NIGHT = Instant.parse("2026-12-30T15:00:00Z").toEpochMilli();
    private static void check(boolean ok,String message) {
        if(!ok)throw new AssertionError(message);
    }
    private static void checkDefaults() {
        PauseSchedule s=PauseSchedule.decode(PauseSchedule.DEFAULT);
        check(s.enabled&&s.windows.size()==1,"new installation must enable pause");
        check("23:00 – 次日 07:00".equals(s.windows.get(0).label()),"cross-midnight label");
        PauseSchedule.Phase before=s.at(NIGHT-1,LOCAL);
        check(!before.paused&&before.next==NIGHT&&before.cutoff(NIGHT-1,500)==501,"pause boundary");
        long end=NIGHT+8*3600000;
        check(s.at(NIGHT,LOCAL).paused&&s.at(NIGHT,LOCAL).next==end,"inclusive start");
        check(s.at(end-1,LOCAL).paused&&!s.at(end,LOCAL).paused,"exclusive end");
        check(s.at(end,LOCAL).next==NIGHT+86400000,"daily repetition");
        System.out.println("PASS default and midnight session boundaries");
    }
    private static void merged() {
        PauseSchedule s=PauseSchedule.decode("1;1380-420;360-480;480-500;690-780;690-780");
        check(s.at(NIGHT,LOCAL).next==NIGHT+560*60000L,"overlap and adjacent minutes form one block");
        check(!s.at(NIGHT+561*60000L,LOCAL).paused&&s.at(NIGHT+561*60000L,LOCAL).next==NIGHT+750*60000L,
                "separate lunch break");
        check(s.at(NIGHT+780*60000L,LOCAL).paused,"second active window");
        check(s.encode().equals(PauseSchedule.decode(s.encode()).encode()),"saved windows round trip");
        PauseSchedule all=PauseSchedule.decode("1;0-720;720-0");
        check(all.fullDay()&&all.at(NIGHT,LOCAL).paused&&all.at(NIGHT,LOCAL).next==Long.MAX_VALUE,
                "no transient restart on a fully covered day");
        System.out.println("PASS multiple, adjacent, overlap, duplicates and all-day schedules");
    }
    private static void changed() {
        PauseSchedule s=PauseSchedule.decode(PauseSchedule.DEFAULT);
        PauseSchedule off=new PauseSchedule(false,s.windows);
        check(!off.at(NIGHT,LOCAL).paused&&off.at(NIGHT,LOCAL).cutoff(NIGHT,120)==Long.MAX_VALUE,
                "disabling while paused");
        check(off.windows.size()==1&&!PauseSchedule.decode(off.encode()).enabled,"disabled windows retained");
        check(!PauseSchedule.decode("0").enabled,"no windows");
        for(String value:new String[]{"1;0-0","1;1440-100","1;90-1500","1;-5-900","1"}){
            try{PauseSchedule.decode(value);throw new AssertionError("bad range accepted");}
            catch(IllegalArgumentException expected){}
        }
        check(s.at(NIGHT,LOCAL).paused&&!s.at(NIGHT,ZoneId.of("UTC")).paused,"timezone jump");
        check(!s.at(NIGHT-120000,LOCAL).paused,"wall clock correction");
        long origin=NIGHT-500;
        check(!PauseSchedule.Cutoff.clockShifted(origin,NIGHT+10000,10500),"normal elapsed time");
        check(PauseSchedule.Cutoff.clockShifted(origin,NIGHT+60000,500),"forward wall-clock change");
        check(PauseSchedule.Cutoff.clockShifted(origin,NIGHT-60000,500),"backward wall-clock change");
        check(!PauseSchedule.Cutoff.clockShifted(origin,NIGHT+50,500),"minor correction must not split");
        System.out.println("PASS disabling, invalid ranges, clock and timezone changes");
    }
    private static void transitions() {
        ZoneId ny=ZoneId.of("America/New_York");
        long skip=Instant.parse("2026-03-08T06:59:00Z").toEpochMilli();
        check(PauseSchedule.decode("1;135-230").at(skip,ny).next==skip+60000L,"skipped hour");
        long repeat=Instant.parse("2026-11-01T05:55:00Z").toEpochMilli();
        PauseSchedule.Phase first=PauseSchedule.decode("1;105-135").at(repeat,ny);
        check(first.paused&&first.next==repeat+300000L,"repeated hour");
        System.out.println("PASS skipped and repeated local hours");
    }
    private static void cutoff() {
        PauseSchedule.Cutoff gate=new PauseSchedule.Cutoff(5100);
        gate.update(1000,2100);
        check(gate.deadline()==2100,"live schedule update");
        gate.update(2100,Long.MAX_VALUE);
        check(gate.deadline()==2100,"late resume reopened old engine");
        PauseSchedule.Cutoff manual=new PauseSchedule.Cutoff(Long.MAX_VALUE);
        manual.stop(1900);manual.update(2000,6000);
        check(manual.deadline()==1900,"manual stop must win");
        check(PauseSchedule.Cutoff.allowed(Long.MAX_VALUE,100,0,4000)==4000,"full capture block");
        check(PauseSchedule.Cutoff.allowed(2100,100,31840,4000)==160,"late callback must trim to 10 ms");
        check(PauseSchedule.Cutoff.allowed(2100,100,32000,4000)==0,"pause leak");
        check(!gate.paused(2099)&&gate.paused(2100),"pre/post read crossing must discard even a lagging buffer");
        check(!manual.paused(2000),"manual stop must drain");
        System.out.println("PASS moving deadline, late callback, stop wins and exact PCM trim");
    }
    private static void samples() throws Exception {
        File dir=Files.createTempDirectory("diary-pause-").toFile();
        ArrayList<File> files=new ArrayList<>();
        ArrayList<Long> timestamps=new ArrayList<>();
        try{
            for(int i=0;i<2;i++){
                long start=i==0?NIGHT-1007:NIGHT+8*3600000L;
                // A deterministic VAD isolates the sample boundary from the room-noise estimator.
                PcmRecorder pcm=new PcmRecorder(dir,true,start,(f,t)->{files.add(f);timestamps.add(t);},
                        new PcmRecorder.SpeechDetector(){
                            public boolean isSpeech(short[] frame,int size){return true;}
                            public void close(){}
                        });
                short[] block=new short[4000];
                for(int j=0;j<block.length;j++)block[j]=(short)((j%2==0?1:-1)*(i==0?350:670));
                long read=0;
                for(int k=0;k<6;k++){
                    int n=PauseSchedule.Cutoff.allowed(i==0?1207:Long.MAX_VALUE,200,read,block.length);
                    if(n==0)break;
                    pcm.append(block,n);read+=n;
                }
                pcm.finish(false);
                check(files.size()==i+1&&timestamps.get(i)==start,"wrong file timestamp");
                ByteBuffer wav=ByteBuffer.wrap(Files.readAllBytes(files.get(i).toPath())).order(ByteOrder.LITTLE_ENDIAN);
                check(wav.capacity()==44+read*2&&wav.getInt(40)==read*2,"boundary frame included unwanted samples");
                wav.position(44);
                while(wav.hasRemaining())check(Math.abs(wav.getShort())==(i==0?350:670),"old pre-roll leaked");
            }
        }finally{
            for(File f:files)Files.deleteIfExists(f.toPath());
            Files.deleteIfExists(dir.toPath());
        }
        System.out.println("PASS previous speech saved and new capture receives no pre-pause audio");
    }
    public static void main(String[] args)throws Exception{
        checkDefaults();merged();changed();transitions();cutoff();samples();
    }
}
