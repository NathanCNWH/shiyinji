package android.app;
import android.content.Context;
public class AlertDialog {
    public interface Click { void click(AlertDialog d,int which); }
    public static AlertDialog current;
    public String title,message,positive;
    private Click yes;
    public void dismiss(){if(current==this)current=null;}
    public void confirm(){dismiss();yes.click(this,1);}
    public static class Builder {
        private final AlertDialog d=new AlertDialog();
        public Builder(Context c){}
        public Builder setTitle(String s){d.title=s;return this;}
        public Builder setMessage(String s){d.message=s;return this;}
        public Builder setPositiveButton(String label,Click callback){d.positive=label;d.yes=callback;return this;}
        public Builder setNegativeButton(String label,Click callback){return this;}
        public AlertDialog show(){current=d;return d;}
    }
}
