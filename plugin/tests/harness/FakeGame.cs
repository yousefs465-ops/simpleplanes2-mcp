// Stand-ins for the game's own classes, with the same full names and member names the server
// reads, so the server can be tested end to end against SP2Link's real server and reader
// (harness --serve). Values are fixed and chosen to be easy to check.

using System.Xml.Linq;

namespace Assets.Scripts
{
    public class GameState
    {
        public static GameState Instance { get; set; }
        public bool IsPaused => false;
        public bool IsInDesigner => false;
        public bool IsInLevel => true;
        public string CurrentLevelName => null;
        public string CurrentMapName => "Wright Isles";
    }
}

namespace Assets.Scripts.Craft
{
    public struct InstrumentData
    {
        public float VerticalSpeed { get; set; }
        public float Speed { get; set; }
    }

    public class AircraftControls
    {
        public float Throttle { get; set; } = 0.75f;
        public float Pitch { get; set; } = 0.1f;
        public float Roll { get; set; }
        public float Yaw { get; set; }
        public float Brake { get; set; }
        public float Flaps { get; set; }
        public float Trim { get; set; }
        public float Vtol { get; set; }
        public bool LandingGearDown { get; set; } = true;
        public bool ParkingBrake { get; set; }
        private bool Activate1 => true;
        private bool Activate2 => false;
        private bool Activate3 => false;
        private bool Activate4 => false;
        private bool Activate5 => false;
        private bool Activate6 => false;
        private bool Activate7 => false;
        private bool Activate8 => true;
    }

    public class AircraftData
    {
        public static string XmlFile;
        public string Name { get; set; } = "Fake Plane";

        public XElement GenerateXml(bool createRigidBodyGroups, bool serializeStats = false) => XElement.Load(XmlFile);
    }

    public class AircraftScript
    {
        public AircraftData Aircraft { get; set; } = new();
        public float AirSpeed { get; set; } = 51.4444f;
        private float IAS => 50f;
        private float TAS => 52f;
        private float GS => 51f;
        public float Altitude => 1000f;
        public float AltitudeAgl => 300f;
        public InstrumentData InstrumentData => new InstrumentData { VerticalSpeed = 2.5f, Speed = 51f };
        private float Heading => 270f;
        private float PitchAngle => 5f;
        private float RollAngle => -2f;
        private float AngleOfAttack => 3f;
        private float AngleOfSlip => 0f;
        private float GForce => 1.02f;
        public AircraftControls Controls { get; } = new();
        public float Fuel => 135f;
        public float FuelCapacity => 270f;
        private float FuelProportion => 0.5f;
        public float CurrentMass => 1234f;
        public float Damage => 0f;
        public bool CriticallyDamaged => false;
        private float Latitude => 12.3f;
        private float Longitude => 45.6f;
        private float Rpm1 => 2400f;
        private string SelectedWeaponName => null;
        private bool TargetLocked => false;
    }
}

namespace Assets.Scripts.Craft.Parts
{
    public class PartData
    {
        public int Id { get; set; }
    }

    public class PartScript
    {
        public PartData Part { get; set; }
    }
}

namespace Assets.Scripts.Flight
{
    public class FlightScenePlayer
    {
        public Assets.Scripts.Craft.AircraftScript Aircraft { get; set; }
    }

    public class FlightSceneScript
    {
        public static FlightSceneScript Instance { get; set; }
        public FlightScenePlayer LocalPlayer { get; set; }
    }
}

namespace Assets.Scripts.Design
{
    public class Designer
    {
        public static Designer Instance { get; set; }
        public Assets.Scripts.Craft.AircraftScript Aircraft { get; set; }
        public Assets.Scripts.Craft.Parts.PartScript SelectedPart { get; set; }
    }
}
