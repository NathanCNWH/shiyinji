package android.content.pm;
public final class Signature {
    public final String fixture;
    public Signature(String s){fixture=s;}
    public boolean equals(Object other){return other instanceof Signature && ((Signature)other).fixture.equals(fixture);}
    public int hashCode(){return fixture.hashCode();}
}
