package android.net;
public final class Uri {
    private final String value;
    private Uri(String value){this.value=value;}
    public static Uri parse(String value){return new Uri(value);}
    public boolean equals(Object o){return o instanceof Uri && value.equals(((Uri)o).value);}
    public int hashCode(){return value.hashCode();}
    public String toString(){return value;}
}
