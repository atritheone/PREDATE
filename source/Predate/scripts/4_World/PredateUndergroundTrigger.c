modded class UndergroundTrigger
{
    override protected bool CanAddObjectAsInsider(Object object)
    {
        // DayZ's filter dereferences this cast after its native IsMan check.
        ManBase entrant = ManBase.Cast(object);
        if (!entrant) return false;
        return super.CanAddObjectAsInsider(entrant);
    }
}
