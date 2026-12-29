package android.database;
import java.util.ArrayList;
public class MatrixCursor implements Cursor {
    public final class RowBuilder {public RowBuilder add(Object value){values.add(value);return this;}}
    public final ArrayList<Object> values=new ArrayList<>();
    public MatrixCursor(String[] names,int n){}
    public RowBuilder newRow(){return new RowBuilder();}
}
